/*
 * Real-browser UI integration test for the Experimental Bode Studio.
 * Evaluate this file in a loaded ScopeSense page (for example through Chrome
 * DevTools Protocol Runtime.evaluate with awaitPromise). It drives the real
 * login, navigation, file input, backend API, dashboard, plots and exports.
 */
(async () => {
  const checks = [];
  const assert = (condition, message) => {
    if (!condition) throw new Error(message);
    checks.push(message);
  };
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const waitFor = async (predicate, label, timeout = 45000) => {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      try {
        if (await predicate()) return true;
      } catch (error) {
        // keep polling while the UI rerenders
      }
      await sleep(120);
    }
    throw new Error(`Timed out waiting for ${label}`);
  };
  window.__bodeUiErrors = [];
  window.addEventListener('error', (event) => window.__bodeUiErrors.push(String(event.message || event.error)));
  window.addEventListener('unhandledrejection', (event) => window.__bodeUiErrors.push(String(event.reason)));

  if (document.getElementById('signin')) {
    document.getElementById('username').value = 'student';
    document.getElementById('password').value = 'Scope471!';
    document.getElementById('signin').requestSubmit();
  }
  await waitFor(() => document.querySelectorAll('.experiment').length > 0, 'experiment library');
  const rcCard = Array.from(document.querySelectorAll('.experiment')).find((card) =>
    (card.querySelector('h2')?.textContent || '').includes('RC low-pass filter')
  );
  assert(Boolean(rcCard), 'RC low-pass demo experiment is available');
  rcCard.querySelector('button').click();
  await waitFor(() => Boolean(document.querySelector('.tabs')), 'experiment tabs');
  const scopeTab = Array.from(document.querySelectorAll('.tabs button')).find((button) =>
    button.textContent.trim() === 'Oscilloscope'
  );
  assert(Boolean(scopeTab), 'Oscilloscope screen exists');
  scopeTab.click();
  await waitFor(() => Boolean(document.getElementById('bode-studio-launcher')), 'Bode launcher on Oscilloscope');
  assert(Boolean(document.getElementById('bodeQuickFiles')), 'Oscilloscope quick CSV upload opens Bode Studio');
  const openButton = Array.from(document.querySelectorAll('#bode-studio-launcher button')).find((button) =>
    button.textContent.includes('Open Bode Studio')
  );
  assert(Boolean(openButton), 'Open Bode Studio button exists');
  openButton.click();
  await waitFor(() => Boolean(document.getElementById('bode-studio-body')) && Boolean(document.getElementById('bode-files')), 'Bode Studio screen');
  assert(Boolean(document.getElementById('bode-studio')), 'Circuit & Bode screen embeds Bode Studio');

  const uploaded = await (() => {
    const fc = 1591.5494309189535;
    const frequencies = [160, 500, 1000, 1591.549, 3000, 8000, 12000];
    const csvFor = (frequency) => {
      const x = frequency / fc;
      const hRe = 1 / (1 + x * x);
      const hIm = -x / (1 + x * x);
      const gain = Math.hypot(hRe, hIm);
      const phase = Math.atan2(hIm, hRe);
      const cycles = 9.37;
      const samplesPerCycle = 40;
      const samples = Math.round(cycles * samplesPerCycle);
      const fs = frequency * samplesPerCycle;
      const lines = ['ScopeSense UI Integration', 'Model,SB-UI', 'Time (ms),Input (mV),Output (V)'];
      for (let index = 0; index < samples; index += 1) {
        const t = index / fs;
        const phi = 0.2;
        const vin = 0.1 + Math.sin(2 * Math.PI * frequency * t + phi);
        const vout = 0.2 + gain * Math.sin(2 * Math.PI * frequency * t + phi + phase);
        lines.push(`${(t * 1e3).toExponential(12)},${(vin * 1e3).toExponential(12)},${vout.toExponential(12)}`);
      }
      return `${lines.join('\n')}\n`;
    };
    const transfer = new DataTransfer();
    frequencies.forEach((frequency) =>
      transfer.items.add(new File([csvFor(frequency)], `rc_${frequency.toFixed(0)}.csv`, { type: 'text/csv' }))
    );
    const input = document.getElementById('bode-files');
    input.files = transfer.files;
    input.dispatchEvent(new Event('change', { bubbles: true }));
    return transfer.files.length;
  })();
  assert(uploaded === 7, 'Seven synthetic CSV measurements selected through the file input');
  await waitFor(() => !bsState.discovering && bsState.dataset && bsState.dataset.names.length === 2, 'channel discovery');
  assert(bsState.dataset.names.join(',') === 'Input,Output', 'Detected channels are displayed');
  assert(!bsState.inputChannel && !bsState.outputChannel, 'Channel selection starts empty and is never guessed');

  const setSelect = (id, value) => {
    const element = document.getElementById(id);
    element.value = value;
    element.dispatchEvent(new Event('change', { bubbles: true }));
  };
  setSelect('bode-input-channel', 'Input');
  await waitFor(() => Boolean(document.getElementById('bode-output-channel')), 'output selector rerender');
  setSelect('bode-output-channel', 'Output');
  await waitFor(() => {
    const button = Array.from(document.querySelectorAll('#bode-upload-panel button')).find((item) =>
      item.textContent.includes('Analyze')
    );
    return button && !button.disabled;
  }, 'analyze CSV button enabled');
  Array.from(document.querySelectorAll('#bode-upload-panel button'))
    .find((item) => item.textContent.includes('Analyze'))
    .click();
  await waitFor(() => !bsState.busySweep && bsState.points.length === 7 && Boolean(bsState.experimental), 'multi-file Bode analysis');
  assert(bsState.experimental.circuit_type === 'lowpass', 'Automatic circuit detection identifies low-pass response');
  assert(Math.abs(bsState.experimental.cutoff_frequency_hz - 1591.55) < 160, 'Experimental cutoff frequency is estimated');
  assert(Boolean(bsState.theory && bsState.theory.available), 'Authoritative server theory curve is available in Practice mode');
  assert(Boolean(bsState.comparison && bsState.comparison.overall_status), 'Theory vs experiment comparison is calculated');
  assert(document.querySelectorAll('.bode-table tbody tr').length === 7, 'Measurement results table lists all CSV points');
  const dashboardText = document.getElementById('bode-dashboard-panel').innerText;
  for (const label of ['THEORETICAL CUTOFF', 'EXPERIMENTAL CUTOFF', 'CUTOFF DEVIATION', 'PASSBAND GAIN', 'BANDWIDTH', 'ROLL-OFF', 'GAIN MAE / RMSE', 'PHASE MAE / RMSE', 'MEASUREMENT CONFIDENCE']) {
    assert(dashboardText.includes(label), `Dashboard shows ${label}`);
  }
  assert(dashboardText.includes('kHz'), 'Dashboard formats frequencies with SI units');

  const canvasStats = (() => {
    const canvas = document.getElementById('bode-mag-canvas');
    const ctx = canvas.getContext('2d');
    const image = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    let cyan = 0;
    let orange = 0;
    for (let index = 0; index < image.length; index += 4) {
      const r = image[index];
      const g = image[index + 1];
      const b = image[index + 2];
      if (g > 160 && b > 130 && r < 150) cyan += 1;
      if (r > 180 && g > 110 && b < 140) orange += 1;
    }
    return { cyan, orange };
  })();
  assert(canvasStats.cyan > 100 && canvasStats.orange > 100, 'Magnitude chart draws experimental and theoretical curves');

  // Hover/touch tooltip and synchronized crosshair.
  const magCanvas = document.getElementById('bode-mag-canvas');
  const rect = magCanvas.getBoundingClientRect();
  const geom = magCanvas._bsGeom;
  const pointerX = rect.left + geom.left + geom.plotW * 0.5;
  const pointerY = rect.top + geom.top + geom.plotH * 0.5;
  magCanvas.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: pointerX, clientY: pointerY, pointerType: 'mouse' }));
  await waitFor(() => document.getElementById('bode-mag-tooltip').style.display === 'block', 'hover tooltip');
  assert(document.getElementById('bode-mag-tooltip').textContent.includes('Experimental'), 'Tooltip shows experimental data');
  assert(bsState.hoverLogF != null, 'Hover crosshair is synchronized across charts');
  magCanvas.dispatchEvent(new PointerEvent('pointerleave', { bubbles: true }));

  // Manual unreliable point and removal.
  const setInput = (id, value) => {
    const element = document.getElementById(id);
    element.value = value;
    element.dispatchEvent(new Event('input', { bubbles: true }));
  };
  setInput('bode-manual-freq', '700');
  setInput('bode-manual-gain', '-1.2');
  setInput('bode-manual-phase', '-23');
  setInput('bode-manual-confidence', '0.1');
  document.querySelector('#bode-manual-panel button').click();
  await waitFor(() => !bsState.analyzing && bsState.points.length === 8, 'manual point analysis');
  assert(document.querySelectorAll('.bode-badge.bad').length >= 1, 'Low-confidence measurement is marked unreliable');
  const removeUnreliable = Array.from(document.querySelectorAll('#bode-manual-panel button')).find((button) =>
    button.textContent.includes('Remove unreliable')
  );
  assert(Boolean(removeUnreliable), 'Remove unreliable action is available');
  removeUnreliable.click();
  await waitFor(() => !bsState.analyzing && bsState.points.length === 7, 'removing unreliable point');

  // Valid manual point and row removal.
  setInput('bode-manual-freq', '800');
  setInput('bode-manual-gain', '-0.1');
  setInput('bode-manual-phase', '-26');
  setInput('bode-manual-confidence', '0.95');
  document.querySelector('#bode-manual-panel button').click();
  await waitFor(() => !bsState.analyzing && bsState.points.length === 8, 'adding valid manual point');
  const manualRow = Array.from(document.querySelectorAll('.bode-table tbody tr')).find((row) =>
    row.textContent.includes('Manual entry')
  );
  assert(Boolean(manualRow), 'Manual point appears in measurement table');
  manualRow.querySelector('button').click();
  await waitFor(() => !bsState.analyzing && bsState.points.length === 7, 'removing manual row');

  // Zoom / reset and SVG/PNG export.
  bodeStudioZoom(0.7);
  assert(bsState.view && bsState.view.xmax - bsState.view.xmin < bsState.lastPlotData.allFrequencies.length, 'Zoom updates the shared frequency window');
  bodeStudioResetZoom();
  assert(bsState.view == null, 'Reset restores the full frequency window');
  const downloads = [];
  const originalDownload = window.bsDownloadBlob;
  window.bsDownloadBlob = (blob, filename) => downloads.push({ filename, type: blob.type, size: blob.size });
  const svg = bodeStudioExportSvg();
  assert(typeof svg === 'string' && svg.includes('<svg') && svg.includes('<path'), 'SVG export contains vector curves');
  bodeStudioExportPng();
  await waitFor(() => downloads.some((entry) => entry.filename.endsWith('.png')), 'PNG export');
  window.bsDownloadBlob = originalDownload;
  assert(downloads.some((entry) => entry.filename.endsWith('.svg')), 'SVG download is produced');
  assert(downloads.some((entry) => entry.filename.endsWith('.png') && entry.size > 1000), 'PNG download contains rendered plot');

  // Theory hidden policy notice must not appear in Practice.
  assert(!bsState.theoryHidden, 'Practice mode keeps theory comparison enabled');
  assert(window.__bodeUiErrors.length === 0, `No browser runtime errors (${window.__bodeUiErrors.join('; ')})`);
  return {
    passed: true,
    checks,
    summary: {
      channels: bsState.dataset.names,
      points: bsState.points.length,
      circuit_type: bsState.experimental.circuit_type,
      cutoff_hz: bsState.experimental.cutoff_frequency_hz,
      theory_hidden: bsState.theoryHidden,
      comparison_status: bsState.comparison?.overall_status,
      canvas_pixels: canvasStats,
      downloads,
    },
  };
})()
