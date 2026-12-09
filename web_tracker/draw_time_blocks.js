(() => {
    const section = document.getElementById('draw-time-blocks');
    const panel = section.querySelector('details');
    const date = section.querySelector('.draw-block-date');
    const league = section.querySelector('.draw-block-league');
    const body = section.querySelector('tbody');
    const empty = section.querySelector('.draw-block-empty');
    const history = section.querySelector('.draw-block-history');
    const percent = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 });
    let days;
    let historicalLeague;

    function rate(draws, played, minimum = 1) {
        return played < minimum ? `— (n=${played})` : `${percent.format(100 * draws / played)} % (n=${played})`;
    }

    function renderHistory() {
        if (historicalLeague === league.value) return;
        historicalLeague = league.value;
        const sizes = new Map();
        for (const matches of Object.values(days)) {
            const slots = new Map();
            for (const match of matches) {
                if (!match.slot || (league.value && match.league !== league.value)) continue;
                if (!slots.has(match.slot)) slots.set(match.slot, { count: 0, draw: false });
                const slot = slots.get(match.slot);
                slot.count++;
                slot.draw ||= match.draw;
            }
            for (const { count, draw } of slots.values()) {
                if (count < 4) continue;
                if (!sizes.has(count)) sizes.set(count, { count: 0, draws: 0 });
                const size = sizes.get(count);
                size.count++;
                size.draws += Number(draw);
            }
        }
        const groups = [...sizes].sort((a, b) => a[0] - b[0]);
        const total = groups.reduce((sum, [, group]) => sum + group.count, 0);
        const draws = groups.reduce((sum, [, group]) => sum + group.draws, 0);
        const detail = groups.map(([size, group]) =>
            `${size} partidos: ${group.draws}/${group.count} (${percent.format(100 * group.draws / group.count)} %)`);
        history.hidden = !total;
        history.textContent = total
            ? `En todo el histórico, franjas de 4 o más partidos con al menos un empate: ${draws}/${total} (${percent.format(100 * draws / total)} %). ${detail.join(' · ')}.`
            : '';
    }

    function render() {
        renderHistory();
        const matches = (days[date.value] || []).filter(match => !league.value || match.league === league.value);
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
            cell.colSpan = 6;
            const count = block.matches.length;
            const draws = block.matches.filter(match => match.draw).length;
            cell.textContent = `${block.slot || 'Fuera de franja'} · ${count} ${count === 1 ? 'partido' : 'partidos'} · ${draws} ${draws === 1 ? 'empate' : 'empates'}`;
            for (const match of block.matches) {
                const row = rows.appendChild(document.createElement('tr'));
                if (match.draw) row.className = 'draw-block-draw';
                const [draws, played, recentDraws, recentPlayed] = match.rates;
                const result = match.score.join('–') + (match.draw ? ' · Empate' : '');
                const values = [match.time, match.league, match.players.join(' – '),
                    rate(draws, played), rate(recentDraws, recentPlayed, 20), result];
                for (const value of values) {
                    row.appendChild(document.createElement('td')).textContent = value;
                }
            }
        }
        body.replaceChildren(rows);
        empty.hidden = matches.length > 0;
    }

    panel.addEventListener('toggle', () => {
        if (!panel.open || days) return;
        days = JSON.parse(section.querySelector('script[type="application/json"]').textContent);
        for (const day of Object.keys(days).sort().reverse()) {
            date.add(new Option(day.split('-').reverse().join('/'), day));
        }
        date.disabled = !date.options.length;
        render();
    });
    date.addEventListener('change', render);
    league.addEventListener('change', render);
})();
