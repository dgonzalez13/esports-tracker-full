(() => {
    const section = document.getElementById('draw-time-blocks');
    const panel = section.querySelector('details');
    const date = section.querySelector('.draw-block-date');
    const league = section.querySelector('.draw-block-league');
    const pending = section.querySelector('.draw-block-pending');
    const completed = section.querySelector('.draw-block-completed');
    const percent = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 });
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
        const blocks = [];
        for (const match of matches) {
            if (!blocks.length || blocks.at(-1).slot !== match.slot) {
                blocks.push({ slot: match.slot, matches: [] });
            }
            blocks.at(-1).matches.push(match);
        }
        const rows = document.createDocumentFragment();
        for (const block of blocks) {
            const heading = rows.appendChild(document.createElement('tr'));
            heading.className = 'draw-block-heading';
            const cell = heading.appendChild(document.createElement('th'));
            cell.colSpan = showResult ? 7 : 6;
            cell.textContent = block.slot || 'Fuera de franja';
            const averages = block.matches.map(match => meanRate(match.rates));
            const highest = block.slot ? Math.max(...averages.filter(value => value !== null)) : -Infinity;
            for (const [index, match] of block.matches.entries()) {
                const row = rows.appendChild(document.createElement('tr'));
                if (match.draw) row.classList.add('draw-block-draw');
                const mean = averages[index];
                if (mean === highest) {
                    row.classList.add(!showResult ? 'draw-block-top-pending'
                        : match.draw ? 'draw-block-top-draw' : 'draw-block-top-miss');
                }
                const [draws, played, recentDraws, recentPlayed] = match.rates;
                const average = mean === null ? '—' : `${percent.format(mean)} %${recentPlayed < 20 ? '*' : ''}`;
                const values = [match.time, match.league, match.players.join(' – '),
                    rate(draws, played), rate(recentDraws, recentPlayed, 20), average];
                if (showResult) values.push(match.score.join('–') + (match.draw ? ' · Empate' : ''));
                for (const value of values) {
                    row.appendChild(document.createElement('td')).textContent = value;
                }
            }
        }
        container.querySelector('tbody').replaceChildren(rows);
        container.querySelector('.table-wrap').hidden = !matches.length;
        container.querySelector('.draw-block-empty').hidden = matches.length > 0;
    }

    function selectedMatches() {
        return (days[date.value] || []).filter(match => !league.value || match.league === league.value);
    }

    function renderPending() {
        const now = Date.now();
        renderTable(pending, selectedMatches().filter(match => match.kickoff > now), false);
    }

    function render() {
        renderPending();
        renderTable(completed, selectedMatches().filter(match => match.score), true);
    }

    panel.addEventListener('toggle', () => {
        if (!panel.open) return;
        if (!days) {
            days = JSON.parse(section.querySelector('script[type="application/json"]').textContent);
            for (const day of Object.keys(days).sort().reverse()) {
                date.add(new Option(day.split('-').reverse().join('/'), day));
            }
            const today = new Date().toLocaleDateString('sv-SE', { timeZone: 'Europe/Madrid' });
            if (days[today]) date.value = today;
            date.disabled = !date.options.length;
        }
        render();
    });
    date.addEventListener('change', render);
    league.addEventListener('change', render);
    setInterval(() => { if (panel.open && days) renderPending(); }, 30000);
})();
