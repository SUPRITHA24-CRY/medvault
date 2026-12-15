(function () {
  // Scroll progress line
  const bar = document.createElement('div');
  bar.id = 'thread-progress';
  document.body.appendChild(bar);
  addEventListener('scroll', () => {
    const max = document.documentElement.scrollHeight - innerHeight;
    bar.style.width = (max > 0 ? scrollY / max * 100 : 0) + '%';
  }, { passive: true });

  // Search box and CSV export for every table
  document.querySelectorAll('.table-container').forEach(box => {
    const table = box.querySelector('table');
    if (!table) return;
    const tools = document.createElement('div');
    tools.className = 'table-tools no-print';
    tools.innerHTML = '<input type="search" class="form-control" placeholder="Filter this table..." aria-label="Filter this table">' +
      '<button type="button" class="btn btn-sm btn-secondary">Export CSV</button>';
    box.insertBefore(tools, table);
    const rows = [...table.tBodies[0].rows];
    tools.querySelector('input').addEventListener('input', e => {
      const q = e.target.value.toLowerCase();
      rows.forEach(r => r.style.display = r.textContent.toLowerCase().includes(q) ? '' : 'none');
    });
    tools.querySelector('button').addEventListener('click', () => {
      const heads = [...table.tHead.rows[0].cells].map(c => c.textContent.trim());
      const skip = heads.map(h => /^actions?$/i.test(h));
      const cell = text => {
        let v = text.replace(/\s+/g, ' ').trim();
        if (/^[=+\-@]/.test(v)) v = "'" + v;           // stop spreadsheet formula injection
        return '"' + v.replace(/"/g, '""') + '"';
      };
      const lines = [heads, ...rows.filter(r => r.style.display !== 'none').map(r => [...r.cells].map(c => {
        const copy = c.cloneNode(true);
        copy.querySelectorAll('.user-cell-avatar').forEach(el => el.remove());   // skip initials
        return copy.textContent;
      }))]
        .map(line => line.filter((_, i) => !skip[i]).map(cell).join(','));
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob(['﻿' + lines.join('\r\n')], { type: 'text/csv' }));
      a.download = 'medvault.csv';
      a.click();
      URL.revokeObjectURL(a.href);
    });
  });

})();
