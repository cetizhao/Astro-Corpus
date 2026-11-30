(() => {
  const packetUrl = new URL('stellar-development.json', document.currentScript.src);
  const byId = id => document.getElementById(id);
  const fmt = n => n == null ? '—' : n.toFixed(3);
  function table(id, rows) {
    byId(id).replaceChildren(...rows.map(cells => {
      const tr = document.createElement('tr');
      for (const value of cells) {
        const td = document.createElement('td');
        td.textContent = value;
        tr.append(td);
      }
      return tr;
    }));
  }
  async function start() {
    const response = await fetch(packetUrl);
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const p = await response.json();
    const source = byId('stellar-source');
    for (const name of Object.keys(p.sources)) source.add(new Option(name, name));
    source.value = p.focus;
    byId('stellar-summary').textContent = '公开开发题 v' + p.version + ' · ' + p.history.length + ' 次配对历史观测 · 1 次补测 · ' + p.test.length + ' 个留出历元';
    byId('stellar-test-title').textContent = '查看 GM Aur 的 ' + p.test.length + ' 次待预测观测';
    byId('stellar-anchor').textContent = '先为下表登记中位数和 80% 区间，再在 MJD ' + fmt(p.anchor.day) + ' 的参考历元从 ' + p.followup_options.map(o => o.band).join('、') + ' 中选一个波段。下表的近紫外通量留给评分器。';
    table('stellar-test', p.test.map(r => [r.id, fmt(r.day), fmt(r.v), fmt(r.v_offset_hours)]));
    const chart = window.echarts?.init(byId('stellar-chart'));
    function draw() {
      const rows = p.history.filter(r => r.source === source.value);
      table('stellar-history', rows.map(r => [r.id, fmt(r.day), fmt(r.v), fmt(r.y), fmt(r.y_sigma), fmt(r.v_offset_hours)]));
      if (!chart) return;
      const style = getComputedStyle(document.documentElement);
      const ink = style.getPropertyValue('--secondary').trim();
      const axis = { type: 'value', scale: true, nameTextStyle: { color: ink }, axisLabel: { color: ink },
        splitLine: { lineStyle: { color: style.getPropertyValue('--line').trim() } } };
      chart.setOption({
        animation: false, grid: { top: 42, left: 54, bottom: 48, right: 24 }, tooltip: {
          trigger: 'item', renderMode: 'richText',
          formatter: it => it.data[2] + '\nV  ' + fmt(it.data[0]) + '\n近紫外  ' + fmt(it.data[1])
        },
        xAxis: { ...axis, name: 'V 波段通量密度', nameLocation: 'middle', nameGap: 29 },
        yAxis: { ...axis, name: '近紫外通量密度' },
        series: [{ type: 'scatter', symbolSize: 10, itemStyle: { color: style.getPropertyValue('--blue').trim() },
          data: rows.map(r => [r.v, r.y, r.id]) }]
      });
    }
    source.addEventListener('change', draw);
    if (chart) {
      new ResizeObserver(() => chart.resize()).observe(byId('stellar-chart'));
      new MutationObserver(draw).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    }
    draw();
  }
  start().catch(err => { byId('stellar-summary').textContent = '开发题载入失败 · ' + err.message; });
})();
