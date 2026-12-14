(() => {
    const section = document.getElementById('draw-time-blocks');
    const panel = section.querySelector('details:not(.draw-block-stats)');
    const date = section.querySelector('.draw-block-date');
    const league = section.querySelector('.draw-block-league');
    const pending = section.querySelector('.draw-block-pending');
    const completed = section.querySelector('.draw-block-completed');
    const stats = section.querySelector('.draw-block-stats');
    const matchList = section.querySelector('.draw-block-list');
    const matchText = matchList.querySelector('textarea');
    const percent = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 });
    const highlightThreshold = 25;
    let days;

    function rate(draws, played, minimum = 1) {
        return played < minimum ? '—' : `${percent.format(100 * draws / played)} %`;
    }

    function meanRate([draws, played, recentDraws, recentPlayed]) {
        if (!played) return null;
        const value = recentPlayed === 20
            ? 50 * (draws / played + recentDraws / recentPlayed)
            : 100 * draws / played;
        return Number(value.toFixed(2));
    }

    function renderTable(container, matches, showResult) {
        const now = Date.now();
        const upcoming = [];
        const blocks = [];
        for (const match of matches) {
            if (!blocks.length || blocks.at(-1).slot !== match.slot) {
                blocks.push({ slot: match.slot, matches: [] });
            }
            blocks.at(-1).matches.push(match);
        }
        const rows = document.createDocumentFragment();
        for (const block of blocks) {
            if (!block.slot) continue;
            const averages = block.matches.map(match => meanRate(match.rates));
            const highest = Math.max(...averages.filter(value => value !== null));
            if (highest <= highlightThreshold) continue;
            const heading = rows.appendChild(document.createElement('tr'));
            heading.className = 'draw-block-heading';
            const cell = heading.appendChild(document.createElement('th'));
            cell.colSpan = 7;
            cell.textContent = block.slot;
            for (const [index, match] of block.matches.entries()) {
                const row = rows.appendChild(document.createElement('tr'));
                const mean = averages[index];
                const started = !showResult && match.kickoff <= now;
                if (mean === highest) {
                    row.classList.add(!showResult ? 'draw-block-top-pending'
                        : match.draw ? 'draw-block-top-draw' : 'draw-block-top-miss');
                    if (!showResult && !started) {
                        upcoming.push(`${match.time.replace(':', '.')} - ${match.players.join(' - ')}`);
                    }
                }
                const [draws, played, recentDraws, recentPlayed] = match.rates;
                const average = mean === null ? '—' : `${percent.format(mean)} %${recentPlayed < 20 ? '*' : ''}`;
                const values = [match.time, match.league, match.players.join(' – '),
                    rate(draws, played), rate(recentDraws, recentPlayed, 20), average];
                if (showResult) values.push(match.score.join('–') + (match.draw ? ' · Empate' : ''));
                else values.push(started ? 'Iniciado · pendiente de resultado' : 'Programado');
                for (const value of values) {
                    row.appendChild(document.createElement('td')).textContent = value;
                }
            }
        }
        const hasVisibleRows = rows.hasChildNodes();
        container.querySelector('tbody').replaceChildren(rows);
        container.querySelector('.table-wrap').hidden = !hasVisibleRows;
        container.querySelector('.draw-block-empty').hidden = hasVisibleRows;
        if (!showResult) {
            const value = upcoming.join('\n\n');
            if (matchText.value !== value) matchText.value = value;
            matchList.hidden = !upcoming.length;
        }
    }

    function selectedMatches() {
        return (days[date.value] || []).filter(match => !league.value || match.league === league.value);
    }

    function renderPending() {
        renderTable(pending, selectedMatches().filter(match => !match.score), false);
    }

    function renderStats() {
        const turns = new Map();
        for (const day of Object.keys(days).sort()) {
            const slots = new Map();
            for (const match of days[day]) {
                if (!match.score || !match.slot || (league.value && match.league !== league.value)) continue;
                const mean = meanRate(match.rates);
                if (mean === null) continue;
                const top = slots.get(match.slot);
                if (!top || mean > top.mean) {
                    slots.set(match.slot, { mean, draw: match.draw });
                } else if (mean === top.mean && match.draw) {
                    top.draw = true;
                }
            }
            for (const slot of [...slots.keys()].sort()) {
                const [hour, minute] = slot.split(':').map(Number);
                const time = hour * 60 + minute;
                let key;
                if (time >= 420 && time <= 720) key = day + '/morning';
                else if (time >= 900 && time <= 1200) key = day + '/afternoon';
                else if (time >= 1380) key = day + '/night';
                else if (time <= 240) {
                    const previousDay = new Date(Date.parse(day) - 86400000).toISOString().slice(0, 10);
                    key = previousDay + '/night';
                } else continue;
                if (!turns.has(key)) turns.set(key, []);
                const top = slots.get(slot);
                if (top.mean > highlightThreshold) turns.get(key).push(top.draw);
            }
        }

        const firstHits = [];
        let eligibleSlots = 0;
        let eligibleTurns = 0;
        let noHit = 0;
        for (const slots of turns.values()) {
            if (!slots.length) continue;
            eligibleSlots += slots.length;
            eligibleTurns++;
            const firstHit = slots.indexOf(true);
            if (firstHit === -1) noHit++;
            else firstHits[firstHit] = (firstHits[firstHit] || 0) + 1;
        }
        stats.querySelector('.draw-block-stats-total').textContent =
            `${eligibleSlots} franjas elegibles en ${eligibleTurns} de ${turns.size} turnos evaluados. ` +
            'Histórico de la liga seleccionada. Turnos de Madrid: 07:00–12:00, 15:00–20:00 y 23:00–04:00. ' +
            'Una franja acierta si empata algún partido con el E% medio máximo superior al 25 %.';
        const rows = document.createDocumentFragment();
        const results = Array.from({ length: 7 },
            (_, index) => [`${index + 1}.ª`, firstHits[index] || 0]);
        const laterHits = firstHits.slice(7).reduce((sum, count) => sum + count, 0);
        results.push(['8.ª o posterior', laterHits], ['Sin acierto', noHit]);
        for (const [label, count] of results) {
            const row = rows.appendChild(document.createElement('tr'));
            row.appendChild(document.createElement('td')).textContent = label;
            row.appendChild(document.createElement('td')).textContent = count;
            row.appendChild(document.createElement('td')).textContent =
                eligibleTurns ? `${percent.format(100 * count / eligibleTurns)} %` : '—';
        }
        stats.querySelector('tbody').replaceChildren(rows);
    }

    function render() {
        renderPending();
        renderTable(completed, selectedMatches().filter(match => match.score), true);
    }

    days = JSON.parse(section.querySelector('script[type="application/json"]').textContent);
    for (const day of Object.keys(days).sort().reverse()) {
        date.add(new Option(day.split('-').reverse().join('/'), day));
    }
    const today = new Date().toLocaleDateString('sv-SE', { timeZone: 'Europe/Madrid' });
    if (days[today]) date.value = today;
    date.disabled = !date.options.length;
    renderStats();
    panel.addEventListener('toggle', () => { if (panel.open) render(); });
    date.addEventListener('change', render);
    league.addEventListener('change', () => {
        render();
        renderStats();
    });
    setInterval(() => { if (panel.open && days) renderPending(); }, 30000);
})();
