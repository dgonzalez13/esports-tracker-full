(() => {
    const section = document.getElementById('draw-time-blocks');
    const panel = section.querySelector('details');
    const date = section.querySelector('.draw-block-date');
    const league = section.querySelector('.draw-block-league');
    const body = section.querySelector('tbody');
    const empty = section.querySelector('.draw-block-empty');
    const percent = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 });
    let days;

    function rate(draws, played, minimum = 1) {
        return played < minimum ? `— (n=${played})` : `${percent.format(100 * draws / played)} % (n=${played})`;
    }

    function render() {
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
