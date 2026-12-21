/* Instructor review for incomplete raster figures (staff-only, review-only).
 * Consumes the existing `incomplete_figures` payload shape and uses the existing
 * local preview/resolve endpoints. No backend changes are required for viewing.
 */
(function () {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const PAGE_FALLBACK = { width: 612, height: 792 };
  const KIND_INFO = {
    R: { label: 'Resistor', pins: ['Terminal A', 'Terminal B'] },
    C: { label: 'Capacitor', pins: ['Plate A', 'Plate B'] },
    L: { label: 'Inductor', pins: ['Terminal A', 'Terminal B'] },
    D: { label: 'Diode', pins: ['Anode', 'Cathode'] },
    V: { label: 'Voltage source', pins: ['Positive (+)', 'Negative (−)'] },
    I: { label: 'Current source', pins: ['Source', 'Return'] },
    Q: { label: 'Bipolar transistor', pins: ['Collector', 'Base', 'Emitter'] },
    M: { label: 'MOSFET', pins: ['Drain', 'Gate', 'Source', 'Body'] },
    E: { label: 'Op-amp / controlled source', pins: ['Output', 'Reference', 'Non-inverting (+)', 'Inverting (−)'] },
    G: { label: 'Ground symbol', pins: [] },
  };
  const CLASS_TO_KIND = {
    resistor: 'R', capacitor: 'C', capacitance: 'C', inductor: 'L', diode: 'D',
    bjt: 'Q', transistor: 'Q', npn: 'Q', pnp: 'Q', mosfet: 'M', fet: 'M',
    voltage_source: 'V', source: 'V', current_source: 'I', opamp: 'E',
    'op-amp': 'E', controlled_source: 'E', ground: 'G',
  };
  const KIND_TO_CLASS = {
    R: 'resistor', C: 'capacitor', L: 'inductor', D: 'diode', V: 'voltage_source',
    I: 'current_source', Q: 'bjt', M: 'mosfet', E: 'op-amp', G: 'ground',
  };
  const ISSUE_LABELS = {
    missing_contact: 'Missing contact', unsupported_active_symbol: 'Unsupported active symbol',
    missing_value: 'Missing value', uncertain_orientation: 'Uncertain orientation',
    ambiguous_pin_junction: 'Ambiguous pin junction', ground_contact: 'Ground contact',
    graph_issue: 'Graph issue', warning: 'Warning',
  };
  const STATUS_LABELS = {
    incomplete: 'Incomplete', editing: 'Editing', validation_required: 'Validation required',
    ready_for_review: 'Ready for review', instructor_approved: 'Instructor approved',
  };
  const STATUS_ORDER = ['incomplete', 'editing', 'validation_required', 'ready_for_review', 'instructor_approved'];
  const STATUS_PILL = {
    incomplete: 'outside', editing: 'borderline', validation_required: 'outside',
    ready_for_review: 'inside', instructor_approved: 'inside',
  };
  const COVERED_UNKNOWN_KINDS = new Set([
    'missing_contact', 'missing_value', 'unsupported_active_symbol', 'uncertain_orientation',
    'ground_contact', 'ambiguous_pin_junction',
  ]);

  const states = new WeakMap();
  const allStates = new Set();
  const managerStates = new WeakMap();
  let globalHandlersReady = false;

  function escR(value) {
    return String(value ?? '').replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }
  function asNumber(value, fallback = 0) {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback;
  }
  function finiteOrNull(value) {
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  }
  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }
  function fmtNum(value, digits = 2) {
    return Number.isFinite(Number(value)) ? Number(value).toFixed(digits) : '—';
  }
  function humanizeKind(kind) {
    const key = String(kind || 'review').toLowerCase();
    return ISSUE_LABELS[key] || key.replace(/[_-]+/g, ' ').replace(/^./, c => c.toUpperCase());
  }
  function kindInfo(kind) {
    return KIND_INFO[String(kind || '').toUpperCase()] || { label: 'Component', pins: ['Pin 1', 'Pin 2'] };
  }
  function classToKind(className, fallback = 'R') {
    const key = String(className || '').toLowerCase().replace(/\s+/g, '_');
    return CLASS_TO_KIND[key] || (KIND_INFO[key.toUpperCase()] ? key.toUpperCase() : fallback);
  }
  function normalizeKind(kind, className) {
    const key = String(kind || '').toUpperCase();
    if (KIND_INFO[key]) return key;
    if (String(className || '').toLowerCase() === 'ground') return 'G';
    return classToKind(className, 'R');
  }
  function classLabelFor(kind, detectedClass) {
    return KIND_INFO[String(kind || '').toUpperCase()]?.label || detectedClass || 'Component';
  }

  /* ---------- Coordinate conversion: PDF bottom-left points -> SVG top-left ---------- */
  function pageInfo(figure) {
    const graph = figure?.graph && typeof figure.graph === 'object' ? figure.graph : {};
    const source = graph.source && typeof graph.source === 'object' ? graph.source : {};
    const raster = source.raster && typeof source.raster === 'object' ? source.raster : {};
    const crop = figure?.crop && typeof figure.crop === 'object' ? figure.crop : {};
    const width = asNumber(source.width, PAGE_FALLBACK.width) || PAGE_FALLBACK.width;
    const height = asNumber(source.height, PAGE_FALLBACK.height) || PAGE_FALLBACK.height;
    const cropPixels = Array.isArray(crop.crop_pixels) ? crop.crop_pixels.map(Number)
      : (Array.isArray(raster.crop_pixels) ? raster.crop_pixels.map(Number) : null);
    const cropSize = Array.isArray(crop.crop_size) ? crop.crop_size.map(Number)
      : (cropPixels && cropPixels.length >= 4 ? [cropPixels[2] - cropPixels[0], cropPixels[3] - cropPixels[1]] : null);
    const workingSize = Array.isArray(crop.working_size) ? crop.working_size.map(Number)
      : (Array.isArray(raster.working_size) ? raster.working_size.map(Number) : cropSize);
    const renderSize = Array.isArray(raster.render_size) ? raster.render_size.map(Number) : null;
    let renderScale = Array.isArray(crop.render_scale) ? crop.render_scale.map(Number)
      : (Array.isArray(raster.render_scale) ? raster.render_scale.map(Number) : null);
    if (!renderScale || !(renderScale[0] > 0) || !(renderScale[1] > 0)) {
      renderScale = renderSize && renderSize[0] > 0 && renderSize[1] > 0
        ? [renderSize[0] / width, renderSize[1] / height]
        : [1550 / Math.max(width, height), 1550 / Math.max(width, height)];
    }
    const bottomLeft = !source.coordinate_system || /bottom[-_ ]?left/i.test(String(source.coordinate_system));
    const bboxPoints = Array.isArray(crop.bbox_points) ? crop.bbox_points.map(Number)
      : (Array.isArray(raster.bbox_points) ? raster.bbox_points.map(Number) : null);
    return {
      width, height, bottomLeft, cropPixels, cropSize, workingSize, renderSize, renderScale,
      bboxPoints, coordinateSystem: source.coordinate_system || 'pdf-points-bottom-left',
    };
  }
  function pdfToSvgPoint(point, page) {
    if (!Array.isArray(point) || point.length < 2) return null;
    const x = Number(point[0]), y = Number(point[1]);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
    return [x, page.bottomLeft ? page.height - y : y];
  }
  function pdfToSvgBox(bbox, page) {
    if (!Array.isArray(bbox) || bbox.length < 4) return null;
    const values = bbox.slice(0, 4).map(Number);
    if (values.some(v => !Number.isFinite(v))) return null;
    const [x0, y0, x1, y1] = values;
    const left = Math.min(x0, x1), right = Math.max(x0, x1);
    if (page.bottomLeft) {
      const topPdf = Math.max(y0, y1), bottomPdf = Math.min(y0, y1);
      return { x: left, y: page.height - topPdf, width: right - left, height: topPdf - bottomPdf };
    }
    return { x: left, y: Math.min(y0, y1), width: right - left, height: Math.abs(y1 - y0) };
  }
  function cropToPdfPoint(point, figure, page) {
    if (!Array.isArray(point) || point.length < 2 || !page.cropPixels || page.cropPixels.length < 4) return null;
    const x = Number(point[0]), y = Number(point[1]);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
    const scale = [page.renderScale[0], page.renderScale[1]];
    const cx = page.cropSize && page.workingSize && page.workingSize[0] ? page.cropSize[0] / page.workingSize[0] : 1;
    const cy = page.cropSize && page.workingSize && page.workingSize[1] ? page.cropSize[1] / page.workingSize[1] : 1;
    return [
      (page.cropPixels[0] + x * cx) / scale[0],
      page.height - (page.cropPixels[1] + y * cy) / scale[1],
    ];
  }
  function cropToSvgPoint(point, figure, page) {
    const pdf = cropToPdfPoint(point, figure, page);
    return pdf ? pdfToSvgPoint(pdf, page) : null;
  }
  function normalizedBoxToPdf(box, figure, page) {
    if (!Array.isArray(box) || box.length < 4 || !page.cropPixels || page.cropPixels.length < 4) return null;
    const [x0, y0, x1, y1] = box.map(Number);
    if ([x0, y0, x1, y1].some(v => !Number.isFinite(v))) return null;
    const rx = (page.cropPixels[2] - page.cropPixels[0]) / page.renderScale[0];
    const ry = (page.cropPixels[3] - page.cropPixels[1]) / page.renderScale[1];
    const leftPdf = (page.cropPixels[0] + Math.min(x0, x1) * (page.cropPixels[2] - page.cropPixels[0])) / page.renderScale[0];
    const rightPdf = (page.cropPixels[0] + Math.max(x0, x1) * (page.cropPixels[2] - page.cropPixels[0])) / page.renderScale[0];
    const topPdf = page.height - (page.cropPixels[1] + Math.min(y0, y1) * (page.cropPixels[3] - page.cropPixels[1])) / page.renderScale[1];
    const bottomPdf = page.height - (page.cropPixels[1] + Math.max(y0, y1) * (page.cropPixels[3] - page.cropPixels[1])) / page.renderScale[1];
    return [leftPdf, bottomPdf, rightPdf, topPdf];
  }
  function symbolPageBBox(symbol, figure, page, graphComponent) {
    const candidates = [symbol?.page_bbox, graphComponent?.bbox];
    for (const candidate of candidates) {
      if (Array.isArray(candidate) && candidate.length >= 4 && candidate.slice(0, 4).every(v => Number.isFinite(Number(v)))) {
        return candidate.slice(0, 4).map(Number);
      }
    }
    if (Array.isArray(symbol?.box)) {
      if (Array.isArray(page.bboxPoints) && page.bboxPoints.length >= 4 && page.bboxPoints.every(v => Number.isFinite(Number(v)))) {
        const [bx0, by0, bx1, by1] = page.bboxPoints;
        const sorted = symbol.box.slice(0, 4).map(Number);
        if (sorted.every(v => Number.isFinite(v))) {
          const x0 = bx0 + Math.min(sorted[0], sorted[2]) * (bx1 - bx0);
          const x1 = bx0 + Math.max(sorted[0], sorted[2]) * (bx1 - bx0);
          const top = by1 - Math.min(sorted[1], sorted[3]) * (by1 - by0);
          const bottom = by1 - Math.max(sorted[1], sorted[3]) * (by1 - by0);
          return [x0, bottom, x1, top];
        }
      }
      return normalizedBoxToPdf(symbol.box, figure, page);
    }
    return null;
  }
  function distance(a, b) {
    if (!a || !b) return Infinity;
    return Math.hypot(Number(a[0]) - Number(b[0]), Number(a[1]) - Number(b[1]));
  }

  /* ---------- Model construction ---------- */
  function messageMentionsId(message, id) {
    const text = String(message || '');
    const needle = String(id || '');
    if (!needle) return false;
    const escaped = needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return new RegExp(`(^|[^A-Za-z0-9_])${escaped}([^A-Za-z0-9_]|$)`).test(text);
  }
  function componentKeyForMessage(message, ids) {
    const text = String(message || '');
    for (const id of ids) {
      if (text.startsWith(`${id}:`) || text.startsWith(`${id} `) || messageMentionsId(text, id)) return id;
    }
    return '';
  }
  function expectedPinsFor(kind) {
    return kindInfo(kind).pins.map(label => ({ label }));
  }
  function nearestContact(pdfPoint, contacts) {
    if (!pdfPoint || !contacts?.length) return null;
    let best = null, bestDistance = Infinity;
    for (const contact of contacts) {
      if (!contact.pdfPoint) continue;
      const d = distance(pdfPoint, contact.pdfPoint);
      if (d < bestDistance && d <= 5) { best = contact; bestDistance = d; }
    }
    return best;
  }
  function buildRasterModel(figure) {
    const page = pageInfo(figure);
    const graph = figure?.graph && typeof figure.graph === 'object' ? figure.graph : {};
    const graphComponents = Array.isArray(graph.components) ? graph.components.filter(c => c && typeof c === 'object') : [];
    const graphById = new Map(graphComponents.map(c => [String(c.id || '').toUpperCase(), c]));
    const graphIssues = (Array.isArray(figure?.graph_issues) ? figure.graph_issues : (Array.isArray(graph.graph_issues) ? graph.graph_issues : []))
      .map(item => String(item ?? '').trim()).filter(Boolean);
    const unknowns = Array.isArray(graph.unknowns) ? graph.unknowns.filter(u => u && typeof u === 'object' && u.message) : [];
    const warnings = (Array.isArray(figure?.warnings) ? figure.warnings : []).map(String).filter(Boolean);
    const rawSymbols = Array.isArray(figure?.symbols) ? figure.symbols.filter(s => s && typeof s === 'object') : [];
    const rawContacts = Array.isArray(figure?.wiring?.contacts) ? figure.wiring.contacts.filter(c => c && typeof c === 'object') : [];
    const contacts = rawContacts.map((contact, index) => {
      const pdfPoint = cropToPdfPoint(contact.point, figure, page);
      return {
        index, id: String(contact.id || ''), side: String(contact.side || ''),
        confidence: finiteOrNull(contact.confidence), pdfPoint,
        svgPoint: pdfPoint ? pdfToSvgPoint(pdfPoint, page) : null,
      };
    }).filter(c => c.svgPoint);
    const combined = [];
    const seen = new Set();
    for (const symbol of rawSymbols) {
      const id = String(symbol.id || '');
      if (!id) continue;
      seen.add(id.toUpperCase());
      combined.push({ symbol, graphComponent: graphById.get(id.toUpperCase()) || null });
    }
    for (const comp of graphComponents) {
      const id = String(comp.id || '');
      if (!id || seen.has(id.toUpperCase())) continue;
      seen.add(id.toUpperCase());
      combined.push({ symbol: null, graphComponent: comp });
    }
    const ids = combined.map(({ symbol, graphComponent }) => String(symbol?.id || graphComponent?.id || '')).filter(Boolean);
    const issueEntries = [];
    const pushIssue = (kind, message, explicitComponent = '') => {
      const text = String(message || '').trim();
      if (!text) return;
      const component = String(explicitComponent || componentKeyForMessage(text, ids) || '').trim();
      const key = `${kind}|${component}|${text}`;
      if (issueEntries.some(entry => entry.key === key)) return;
      issueEntries.push({ key, kind: kind || 'review', message: text, component });
    };
    for (const issue of graphIssues) pushIssue('graph_issue', issue);
    for (const unknown of unknowns) pushIssue(String(unknown.kind || 'unknown'), String(unknown.message || ''), String(unknown.component || ''));
    for (const warning of Array.isArray(graph.warnings) ? graph.warnings : []) pushIssue('warning', warning);

    const symbols = combined.map(({ symbol, graphComponent }, index) => {
      const id = String(symbol?.id || graphComponent?.id || '');
      const detectedClass = String(symbol?.class || graphComponent?.type || '').trim();
      const kind = normalizeKind(graphComponent?.kind, detectedClass);
      const isGround = kind === 'G' || detectedClass.toLowerCase() === 'ground';
      const pageBbox = symbolPageBBox(symbol, figure, page, graphComponent);
      const svgBox = pageBbox ? pdfToSvgBox(pageBbox, page) : null;
      const score = finiteOrNull(symbol?.score ?? graphComponent?.confidence);
      const componentContacts = contacts.filter(c => c.id.toUpperCase() === id.toUpperCase());
      const graphPins = Array.isArray(graphComponent?.pins) ? graphComponent.pins.filter(p => p && typeof p === 'object') : [];
      const detectedPins = graphPins.map((pin, pinIndex) => {
        const pdfPoint = Array.isArray(pin.point) ? pin.point.slice(0, 2).map(Number) : null;
        const validPoint = pdfPoint && pdfPoint.every(Number.isFinite) ? pdfPoint : null;
        const contact = nearestContact(validPoint, componentContacts);
        return {
          detectedIndex: pinIndex,
          name: String(pin.name || `p${pinIndex + 1}`),
          net: String(pin.net ?? ''),
          pdfPoint: validPoint,
          svgPoint: validPoint ? pdfToSvgPoint(validPoint, page) : null,
          side: contact?.side || '',
          contactConfidence: contact?.confidence ?? null,
          contactIndex: contact?.index ?? null,
        };
      });
      const flags = {};
      if (graphComponent) {
        for (const key of ['orientation_uncertain', 'pin_order_uncertain', 'polarity_uncertain', 'partial_contacts', 'inferred']) {
          if (graphComponent[key]) flags[key] = true;
        }
      }
      const issues = issueEntries.filter(issue => issue.component && issue.component.toUpperCase() === id.toUpperCase());
      const confidence = score ?? finiteOrNull(graphComponent?.confidence);
      const lowConfidence = confidence != null && confidence < 0.7;
      const uncertain = isGround ? issues.length > 0 : (Object.keys(flags).length > 0 || issues.length > 0 || lowConfidence);
      const mappedContactIndexes = new Set(detectedPins.map(p => p.contactIndex).filter(v => v != null));
      const extraContacts = componentContacts.filter(c => !mappedContactIndexes.has(c.index));
      const rawValue = String(graphComponent?.value ?? '?').trim() || '?';
      return {
        index, id, symbolKey: id.toUpperCase(), detectedClass, kind, isGround, pageBbox, svgBox,
        score, confidence, rawValue, graphComponent, symbol, graphPins: detectedPins, contacts: componentContacts,
        extraContacts, flags, issues, uncertain, elementType: graphComponent?.type || detectedClass || KIND_TO_CLASS[kind] || 'component',
      };
    });

    const graphWires = Array.isArray(graph.wires) ? graph.wires.filter(w => w && typeof w === 'object') : [];
    let wires = graphWires.map((wire, index) => {
      const points = Array.isArray(wire.points) ? wire.points.map(p => pdfToSvgPoint(p, page)).filter(Boolean) : [];
      return {
        index, points, pdfPoints: Array.isArray(wire.points) ? wire.points : [],
        confidence: finiteOrNull(wire.confidence), evidence: Array.isArray(wire.evidence) ? wire.evidence : [],
      };
    }).filter(wire => wire.points.length >= 2);
    if (!wires.length && Array.isArray(figure?.wiring?.segments)) {
      wires = figure.wiring.segments.map((segment, index) => {
        const points = Array.isArray(segment) ? segment.map(p => cropToSvgPoint(p, figure, page)).filter(Boolean) : [];
        return { index, points, pdfPoints: [], confidence: null, evidence: [{ kind: 'raster-wire-segment' }] };
      }).filter(wire => wire.points.length >= 2);
    }

    const graphJunctions = Array.isArray(graph.junctions) ? graph.junctions.filter(j => j && typeof j === 'object') : [];
    let junctions = graphJunctions.map((junction, index) => {
      const svgPoint = pdfToSvgPoint(junction.point, page);
      return {
        index, point: svgPoint, pdfPoint: Array.isArray(junction.point) ? junction.point.slice(0, 2) : null,
        kind: String(junction.kind || 'junction'), verified: junction.verified !== false,
        evidence: Array.isArray(junction.evidence) ? junction.evidence : [],
      };
    }).filter(j => j.point);
    if (!junctions.length && Array.isArray(figure?.wiring?.junctions)) {
      junctions = figure.wiring.junctions.map((junction, index) => {
        const pdfPoint = cropToPdfPoint(junction.point, figure, page);
        const svgPoint = pdfPoint ? pdfToSvgPoint(pdfPoint, page) : null;
        return {
          index, point: svgPoint, pdfPoint, kind: String(junction.kind || 'junction'),
          verified: junction.verified !== false, evidence: [],
        };
      }).filter(j => j.point);
    }

    const labels = (Array.isArray(graph.labels) ? graph.labels : []).map((label, index) => {
      const bbox = Array.isArray(label?.bbox) ? pdfToSvgBox(label.bbox, page) : null;
      return {
        index, text: String(label?.text || ''), bbox, role: String(label?.role || ''),
        confidence: finiteOrNull(label?.confidence),
      };
    }).filter(label => label.text && label.bbox);

    const nets = (Array.isArray(graph.nets) ? graph.nets : []).map(net => ({
      name: String(net?.name || ''), pins: Array.isArray(net?.pins) ? net.pins : [],
      ground: !!net?.ground, geometricKeys: net?.geometric_keys ?? '',
    }));
    const issues = issueEntries.map((issue, index) => {
      let symbolIndex = null;
      if (issue.component) {
        const found = symbols.findIndex(sym => sym.id.toUpperCase() === issue.component.toUpperCase());
        if (found >= 0) symbolIndex = found;
      }
      return { ...issue, index, symbolIndex };
    });
    const pageNumber = Number(figure?.page);
    const rawFigureBox = Array.isArray(figure?.crop?.bbox_points) && figure.crop.bbox_points.length >= 4
      ? figure.crop.bbox_points
      : (Array.isArray(graph.figure?.bbox) && graph.figure.bbox.length >= 4 ? graph.figure.bbox : null);
    const figureBox = rawFigureBox ? pdfToSvgBox(rawFigureBox, page) : null;
    const model = {
      page: Number.isInteger(pageNumber) && pageNumber > 0 ? pageNumber : null,
      pageInfo: page,
      figureBox: figureBox && figureBox.width > 1 && figureBox.height > 1 ? figureBox : null,
      title: String(figure?.title || 'Incomplete raster figure'),
      figureLabel: String(figure?.figure || ''),
      reason: String(figure?.reason || '').trim(),
      warnings,
      symbols, wires, junctions, labels, contacts, nets, issues,
      graphIssues, unknowns,
      status: String(figure?.status || 'incomplete'),
      staffOnly: figure?.staff_only !== false,
      reviewOnly: figure?.review_only !== false,
      autoGrade: figure?.auto_grade === true,
      draftEmitted: figure?.draft_emitted === true,
      counts: {
        symbols: symbols.length,
        components: symbols.filter(s => !s.isGround).length,
        grounds: symbols.filter(s => s.isGround).length,
        wires: wires.length,
        junctions: junctions.length,
        uncertain: symbols.filter(s => s.uncertain).length,
        issues: issues.length,
      },
    };
    return model;
  }

  function createDraftFromModel(model) {
    const components = [];
    for (const symbol of model.symbols) {
      if (symbol.isGround) continue;
      const info = kindInfo(symbol.kind);
      const pins = info.pins.map((label, pinIndex) => {
        const detected = symbol.graphPins[pinIndex] || null;
        return {
          label,
          net: detected?.net ?? '',
          detected: !!detected,
          detectedName: detected?.name || '',
          point: detected?.pdfPoint || null,
          svgPoint: detected?.svgPoint || null,
          side: detected?.side || '',
          contactConfidence: detected?.contactConfidence ?? null,
        };
      });
      components.push({
        symbolIndex: symbol.index,
        originalId: symbol.id,
        added: false,
        id: symbol.id,
        kind: symbol.kind,
        type: symbol.elementType,
        detectedClass: symbol.detectedClass,
        detectedKind: symbol.kind,
        value: symbol.rawValue,
        score: symbol.score,
        pageBbox: symbol.pageBbox,
        pins,
        extraContacts: symbol.extraContacts.map(c => ({ ...c })),
        flags: { ...symbol.flags },
        issues: symbol.issues.map(issue => ({ ...issue })),
        uncertain: symbol.uncertain,
        confirmations: { orientation: false, pin_order: false, polarity: false },
        syntheticBox: null,
      });
    }
    const usedNets = [];
    for (const component of components) {
      for (const pin of component.pins) {
        const net = String(pin.net || '').trim();
        if (net && net !== '0' && !usedNets.includes(net)) usedNets.push(net);
      }
    }
    const sources = components.filter(c => c.kind === 'V').map(c => c.id);
    return {
      components,
      checkConfig: {
        source: sources[0] || '',
        output: usedNets[0] || '',
        frequency: '1000',
        amplitude: '1',
        waveform: 'sine',
      },
      confirmations: { ground: false, junction: false, reviewed: false },
      notes: '',
    };
  }
  function composeDraftNetlist(draft) {
    const errors = [];
    const warnings = [];
    const components = Array.isArray(draft?.components) ? draft.components : [];
    if (!components.length) errors.push('No components are available in this local draft.');
    const seenIds = new Set();
    const rows = [];
    const nets = new Set();
    for (const component of components) {
      const id = String(component.id || '').trim().toUpperCase();
      const kind = String(component.kind || '').toUpperCase();
      if (!/^[RCLVIDQME][A-Z0-9_]{1,18}$/.test(id)) {
        errors.push(`${id || 'Component'}: use a valid SPICE component ID (letter R/C/L/V/I/D/Q/M/E plus 1–18 letters or digits).`);
      } else if (id[0] !== kind) {
        errors.push(`${id}: the component ID must start with ${kind} to match its selected type.`);
      }
      if (seenIds.has(id)) errors.push(`${id}: duplicate component ID.`);
      seenIds.add(id);
      const info = kindInfo(kind);
      const pins = Array.isArray(component.pins) ? component.pins : [];
      const nodes = [];
      for (let j = 0; j < info.pins.length; j++) {
        const raw = String(pins[j]?.net ?? '').trim();
        let node = raw;
        if (/^(gnd|ground)$/i.test(node)) node = '0';
        if (!node) {
          errors.push(`${id} ${info.pins[j]}: assign a net or 0 (ground).`);
          nodes.push('?');
          continue;
        }
        if (!/^[A-Za-z0-9_]{1,20}$/.test(node)) {
          errors.push(`${id} ${info.pins[j]}: net "${raw}" must use 1–20 letters, digits or underscores.`);
          nodes.push('?');
          continue;
        }
        nodes.push(node);
        nets.add(node.toLowerCase());
      }
      const value = String(component.value ?? '').trim();
      if (!value || value === '?') {
        errors.push(`${id}: enter a value${kind === 'D' || kind === 'Q' || kind === 'M' ? ' or supported model' : ''}.`);
      }
      rows.push(`${id} ${nodes.join(' ')} ${value || '?'}`);
    }
    if (!nets.has('0')) errors.push('Connect at least one pin to ground node 0 before checking.');
    const config = draft?.checkConfig || {};
    const source = String(config.source || '').trim();
    const output = String(config.output || '').trim();
    const frequency = String(config.frequency ?? '').trim();
    const amplitude = String(config.amplitude ?? '').trim();
    const voltageSources = components.filter(c => String(c.kind).toUpperCase() === 'V').map(c => String(c.id).toUpperCase());
    if (!source) errors.push('Choose a voltage source (V) for the local check.');
    else if (!voltageSources.includes(source.toUpperCase())) errors.push(`Drive source ${source} is not a voltage-source component in this draft.`);
    if (!output) errors.push('Choose an output node for the local check.');
    else if (!nets.has(output.toLowerCase()) || output === '0') errors.push(`Output node ${output} is not connected in this draft.`);
    if (!frequency) errors.push('Enter a drive frequency in Hz.');
    else if (!Number.isFinite(Number(frequency)) || Number(frequency) <= 0) errors.push('Drive frequency must be a positive number in Hz.');
    if (amplitude === '') errors.push('Enter a peak amplitude in volts.');
    else if (!Number.isFinite(Number(amplitude)) || Number(amplitude) < 0) errors.push('Peak amplitude must be zero or a positive number in volts.');
    const netlist = rows.join('\n');
    return {
      ok: errors.length === 0,
      errors: [...new Set(errors)],
      warnings,
      netlist,
      config: { source, output: output.toLowerCase(), frequency, amplitude, waveform: 'sine' },
    };
  }
  function nextUniqueId(kind, currentId, components, symbolIndex) {
    const base = String(currentId || `${kind}1`).toUpperCase();
    const suffix = base.replace(/^[A-Z]/, '') || '1';
    let candidate = `${kind}${suffix}`;
    const used = new Set(components.filter(c => c.symbolIndex !== symbolIndex).map(c => String(c.id).toUpperCase()));
    if (!used.has(candidate)) return candidate;
    let n = 1;
    while (used.has(`${kind}${n}`)) n++;
    return `${kind}${n}`;
  }
  function updatePinsForKind(component, newKind) {
    const labels = kindInfo(newKind).pins;
    const previous = Array.isArray(component.pins) ? component.pins : [];
    component.pins = labels.map((label, index) => {
      const old = previous[index];
      if (old) return { ...old, label };
      return { label, net: '', detected: false, detectedName: '', point: null, svgPoint: null, side: '', contactConfidence: null };
    });
  }

  /* ---------- State and history ---------- */
  function getState(figure, index, importedData) {
    let state = states.get(figure);
    if (!state) {
      const model = buildRasterModel(figure);
      const draft = createDraftFromModel(model);
      state = {
        figure, index, importRef: importedData, model, draft, original: clone(draft),
        history: [], redo: [], dirty: false,
        selection: null,
        viewMode: 'overlay',
        layers: { components: true, wires: true, junctions: true, pins: true, labels: true, flags: true },
        zoom: 1, tx: 0, ty: 0, base: { w: 0, h: 0 }, layoutPending: false, viewInitialized: false,
        autoFit: model.figureBox ? 'figure' : 'page',
        fullscreen: false,
        preview: { status: 'idle', message: '', token: 0, src: '' },
        check: { status: 'idle', message: '', token: 0, result: null, errors: [], title: '' },
        localSymbols: new Map(),
        nextLocalIndex: 10000,
        compareView: 'edited',
        persistent: null,
        diff: null,
        dom: {}, resizeObserver: null, windowResize: null, layoutRaf: null,
      };
      states.set(figure, state);
      allStates.add(state);
    } else {
      state.figure = figure;
      state.index = index;
      state.importRef = importedData;
    }
    return state;
  }
  function activeStateList(importedData = null) {
    return [...allStates].filter(state => {
      const root = state.dom?.root;
      return state.dom?.root?.isConnected && (!importedData || state.importRef === importedData);
    });
  }
  function hasUnsavedRasterDrafts() {
    return [...allStates].some(state => state.dirty);
  }
  function syncDirty(state) {
    if (state.persistent?.id) {
      state.dirty = serverGraphSignature(serializeDraftForServer(state.draft)) !== (state.serverBaselineSig || '');
    } else {
      state.dirty = JSON.stringify(state.draft) !== JSON.stringify(state.original);
    }
    const root = state.dom?.root;
    if (root) {
      root.classList.toggle('is-dirty', state.dirty);
      const badge = root.querySelector('[data-raster-dirty-badge]');
      if (badge) {
        badge.textContent = state.dirty ? 'Unsaved local draft' : 'No local edits';
        badge.className = 'raster-badge' + (state.dirty ? ' is-dirty' : '');
      }
    }
    updateUndoButtons(state);
    if (state.persistent?.id) {
      if (state.dirty) scheduleAutosave(state); else clearAutosave(state);
    }
    if (state.importRef) updateManagerForImport(state.importRef);
  }
  function updateUndoButtons(state) {
    const root = state.dom?.root;
    if (!root) return;
    const undo = root.querySelector('[data-raster-undo]');
    const redo = root.querySelector('[data-raster-redo]');
    const reset = root.querySelector('[data-raster-reset]');
    if (undo) undo.disabled = !state.history.length;
    if (redo) redo.disabled = !state.redo.length;
    if (reset) reset.disabled = !state.dirty && !state.history.length;
  }
  function invalidateCheck(state, message = '') {
    if (!state) return;
    state.check.token = (state.check.token || 0) + 1;
    state.check = { status: message ? 'stale' : 'idle', message, token: state.check.token, result: null, errors: [], title: '' };
    renderCheck(state);
  }
  function commitDraftEdit(state, mutator, options = {}) {
    const before = clone(state.draft);
    mutator(state.draft);
    if (JSON.stringify(before) === JSON.stringify(state.draft)) return false;
    state.history.push(before);
    if (state.history.length > 60) state.history.shift();
    state.redo = [];
    invalidateCheck(state, 'Draft changed since the last local check. Run the check again.');
    syncDirty(state);
    if (options.selectSymbolIndex != null) state.selection = { type: 'component', index: options.selectSymbolIndex };
    if (options.refreshOverlay !== false) refreshOverlay(state);
    refreshSidePanels(state);
    return true;
  }
  function undoDraft(state) {
    if (!state.history.length) return;
    state.redo.push(clone(state.draft));
    state.draft = state.history.pop();
    if (state.selection?.type === 'component' && !findDraftComponent(state, state.selection.index)) state.selection = null;
    invalidateCheck(state, 'Draft restored from undo. Run the local check again if needed.');
    syncDirty(state);
    refreshOverlay(state);
    refreshSidePanels(state);
  }
  function redoDraft(state) {
    if (!state.redo.length) return;
    state.history.push(clone(state.draft));
    state.draft = state.redo.pop();
    if (state.selection?.type === 'component' && !findDraftComponent(state, state.selection.index)) state.selection = null;
    invalidateCheck(state, 'Draft restored from redo. Run the local check again if needed.');
    syncDirty(state);
    refreshOverlay(state);
    refreshSidePanels(state);
  }
  function resetDraft(state) {
    if (!state.dirty && !state.history.length) return;
    if (typeof confirm === 'function' && !confirm('Reset all local corrections for this incomplete figure?')) return;
    state.draft = clone(state.original);
    state.history = [];
    state.redo = [];
    if (state.selection?.type === 'component' && !findDraftComponent(state, state.selection.index)) state.selection = null;
    invalidateCheck(state, 'Local draft reset to the detected figure. Nothing was saved.');
    syncDirty(state);
    refreshOverlay(state);
    refreshSidePanels(state);
  }
  function findDraftComponent(state, symbolIndex) {
    return state.draft.components.find(component => component.symbolIndex === symbolIndex) || null;
  }
  function modelSymbolFor(state, symbolIndex) {
    return state.model.symbols.find(symbol => symbol.index === symbolIndex) || state.localSymbols.get(symbolIndex) || null;
  }
  function kindToClass(kind) {
    return KIND_TO_CLASS[String(kind || '').toUpperCase()] || 'resistor';
  }
  function nextSyntheticBox(state) {
    const figureBox = state.model.figureBox;
    const addedCount = state.draft.components.filter(comp => comp.added).length;
    if (figureBox && figureBox.width > 20 && figureBox.height > 20) {
      const width = Math.min(34, Math.max(16, figureBox.width / 6));
      const height = Math.min(44, Math.max(20, figureBox.height / 9));
      const stepX = width + 10;
      const stepY = height + 10;
      const cols = Math.max(1, Math.floor((figureBox.width - 12) / stepX));
      const col = addedCount % cols;
      const row = Math.floor(addedCount / cols);
      const x = Math.max(figureBox.x + 4, Math.min(figureBox.x + figureBox.width - width - 4, figureBox.x + 8 + col * stepX));
      const y = Math.max(figureBox.y + 4, Math.min(figureBox.y + figureBox.height - height - 4, figureBox.y + 8 + row * stepY));
      return [x, y, width, height];
    }
    const page = state.model.pageInfo;
    const width = 34, height = 44;
    const x = Math.min(page.width - width - 8, 24 + (addedCount % 4) * 46);
    const y = Math.min(page.height - height - 8, 24 + Math.floor(addedCount / 4) * 54);
    return [x, y, width, height];
  }
  function pseudoSymbolFor(state, symbolIndex, box, id, kind, type) {
    const page = state.model.pageInfo;
    const rect = Array.isArray(box) && box.length >= 4 ? box.slice(0, 4).map(Number) : nextSyntheticBox(state);
    return {
      index: symbolIndex, id, symbolKey: String(id).toUpperCase(), detectedClass: type || kindToClass(kind),
      kind, isGround: false, pageBbox: null,
      svgBox: { x: rect[0], y: rect[1], width: rect[2], height: rect[3] },
      score: null, confidence: null, rawValue: '?', graphComponent: null, symbol: null,
      graphPins: [], contacts: [], extraContacts: [], flags: {}, issues: [],
      uncertain: false, elementType: type || kindToClass(kind), added: true, pageWidth: page.width,
    };
  }
  function syncLocalSymbolMeta(state, component) {
    if (!component?.added) return;
    const existing = state.localSymbols.get(component.symbolIndex);
    const box = component.syntheticBox || existing?.svgBox && [existing.svgBox.x, existing.svgBox.y, existing.svgBox.width, existing.svgBox.height] || nextSyntheticBox(state);
    const pseudo = pseudoSymbolFor(state, component.symbolIndex, box, component.id, component.kind, component.type);
    state.localSymbols.set(component.symbolIndex, pseudo);
  }
  function selectableSymbols(state) {
    const output = [];
    for (const symbol of state.model.symbols) {
      if (symbol.isGround || findDraftComponent(state, symbol.index)) output.push(symbol);
    }
    for (const [index, symbol] of state.localSymbols.entries()) {
      if (findDraftComponent(state, index)) output.push(symbol);
    }
    return output;
  }
  function requiredConfirmationsForSymbol(symbol) {
    const required = {
      orientation: !!symbol.flags?.orientation_uncertain,
      pin_order: !!symbol.flags?.pin_order_uncertain,
      polarity: !!symbol.flags?.polarity_uncertain,
    };
    for (const issue of symbol.issues || []) {
      if (issue.kind === 'unsupported_active_symbol') {
        required.orientation = true; required.pin_order = true; required.polarity = true;
      } else if (issue.kind === 'uncertain_orientation') {
        required.orientation = true; required.pin_order = true;
      }
    }
    return required;
  }
  function figureRequirements(state) {
    const issues = state.model.issues.filter(issue => issue.kind !== 'graph_issue' && issue.kind !== 'warning');
    return {
      ground: issues.some(issue => issue.kind === 'ground_contact' || /ground.*contact/i.test(issue.message || '')),
      junction: issues.some(issue => issue.kind === 'ambiguous_pin_junction'),
      reviewed: issues.some(issue => !COVERED_UNKNOWN_KINDS.has(issue.kind)),
    };
  }
  function componentDisplayId(state, symbol) {
    const draft = state && !symbol.isGround ? findDraftComponent(state, symbol.index) : null;
    return draft?.id || symbol.id;
  }
  function componentKind(state, symbol) {
    const draft = state && !symbol.isGround ? findDraftComponent(state, symbol.index) : null;
    return draft?.kind || symbol.kind;
  }
  function componentClassLabel(state, symbol) {
    const draft = state && !symbol.isGround ? findDraftComponent(state, symbol.index) : null;
    return draft ? KIND_INFO[draft.kind]?.label || draft.type || 'Component' : (symbol.isGround ? 'Ground symbol' : classLabelFor(symbol.kind, symbol.detectedClass));
  }
  function componentScore(symbol) {
    const score = finiteOrNull(symbol.score);
    return score == null ? 'not reported' : score.toFixed(2);
  }

  function serializeDraftForServer(draft) {
    const components = (Array.isArray(draft?.components) ? draft.components : []).map(component => ({
      original_id: component.added ? null : (component.originalId || null),
      symbol_index: Number.isInteger(component.symbolIndex) ? component.symbolIndex : null,
      added: !!component.added,
      id: String(component.id || '').toUpperCase(),
      kind: String(component.kind || '').toUpperCase(),
      type: component.type || kindToClass(component.kind),
      value: String(component.value ?? '').trim() || '?',
      pins: (component.pins || []).map(pin => ({
        label: pin.label || '',
        net: String(pin.net ?? '').trim(),
        detected: !!pin.detected,
        point: Array.isArray(pin.point) ? pin.point.slice(0, 2) : null,
        side: pin.side || '',
        contact_confidence: pin.contactConfidence ?? null,
      })),
      confirmations: {
        orientation: !!component.confirmations?.orientation,
        pin_order: !!component.confirmations?.pin_order,
        polarity: !!component.confirmations?.polarity,
      },
      synthetic_box: Array.isArray(component.syntheticBox) ? component.syntheticBox.slice(0, 4) : null,
    }));
    const config = draft?.checkConfig || {};
    return {
      schema: 'scopesense.raster_edit/1',
      components,
      checkConfig: {
        source: String(config.source ?? ''),
        output: String(config.output ?? ''),
        frequency: String(config.frequency ?? '1000'),
        amplitude: String(config.amplitude ?? '1'),
        waveform: String(config.waveform || 'sine'),
      },
      confirmations: {
        ground: !!draft?.confirmations?.ground,
        junction: !!draft?.confirmations?.junction,
        reviewed: !!draft?.confirmations?.reviewed,
      },
      notes: String(draft?.notes || ''),
    };
  }
  function draftFromEditedGraph(state, editedGraph) {
    const raw = editedGraph && typeof editedGraph === 'object' ? editedGraph : {};
    const rawComponents = Array.isArray(raw.components) ? raw.components : [];
    const originals = new Map(state.model.symbols.filter(sym => !sym.isGround).map(sym => [sym.id.toUpperCase(), sym]));
    const localSymbols = new Map();
    let nextLocal = 10000;
    const components = [];
    for (const item of rawComponents) {
      if (!item || typeof item !== 'object') continue;
      const originalId = String(item.original_id || '').trim().toUpperCase();
      const origSymbol = originalId ? originals.get(originalId) : null;
      const added = boolFlag(item.added) || !origSymbol;
      let symbol = null;
      let symbolIndex = null;
      if (added) {
        symbolIndex = Number.isInteger(item.symbol_index) && item.symbol_index >= 10000 ? item.symbol_index : nextLocal++;
        while (localSymbols.has(symbolIndex)) symbolIndex = nextLocal++;
        const box = Array.isArray(item.synthetic_box) && item.synthetic_box.length >= 4
          ? item.synthetic_box.slice(0, 4).map(Number)
          : nextSyntheticBox({ model: state.model, draft: { components } });
        symbol = pseudoSymbolFor(state, symbolIndex, box, String(item.id || 'R1').toUpperCase(), String(item.kind || 'R').toUpperCase(), item.type || '');
        localSymbols.set(symbolIndex, symbol);
      } else {
        symbol = origSymbol;
        symbolIndex = symbol.index;
      }
      const kind = normalizeKind(item.kind, item.type || symbol.detectedClass);
      const labels = kindInfo(kind).pins;
      const savedPins = Array.isArray(item.pins) ? item.pins : [];
      const pins = labels.map((label, pinIndex) => {
        const rawPin = savedPins[pinIndex] && typeof savedPins[pinIndex] === 'object' ? savedPins[pinIndex] : {};
        const detected = symbol.graphPins?.[pinIndex] || null;
        const point = Array.isArray(rawPin.point) ? rawPin.point.slice(0, 2).map(Number) : (detected?.pdfPoint || null);
        const svgPoint = point && point.length >= 2 && point.every(Number.isFinite)
          ? pdfToSvgPoint(point, state.model.pageInfo)
          : (detected?.svgPoint || null);
        let net = String(rawPin.net ?? '').trim();
        if (/^(gnd|ground)$/i.test(net)) net = '0';
        return {
          label: String(rawPin.label || label),
          net,
          detected: rawPin.detected != null ? !!rawPin.detected : !!detected,
          detectedName: detected?.name || '',
          point,
          svgPoint,
          side: String(rawPin.side ?? detected?.side ?? ''),
          contactConfidence: rawPin.contact_confidence ?? rawPin.contactConfidence ?? detected?.contactConfidence ?? null,
        };
      });
      const conf = item.confirmations && typeof item.confirmations === 'object' ? item.confirmations : {};
      const box = added && symbol ? symbol.svgBox : null;
      components.push({
        symbolIndex,
        originalId: added ? null : symbol.id,
        added,
        id: String(item.id || symbol.id || 'R1').toUpperCase(),
        kind,
        type: item.type || kindToClass(kind),
        detectedClass: added ? 'added' : symbol.detectedClass,
        detectedKind: added ? kind : symbol.kind,
        value: String(item.value ?? '?').trim() || '?',
        score: added ? null : symbol.score,
        pageBbox: added ? null : symbol.pageBbox,
        pins,
        extraContacts: added ? [] : (symbol.extraContacts || []).map(contact => ({ ...contact })),
        flags: added ? {} : { ...symbol.flags },
        issues: added ? [] : (symbol.issues || []).map(issue => ({ ...issue })),
        uncertain: added ? false : symbol.uncertain,
        confirmations: {
          orientation: !!conf.orientation,
          pin_order: !!conf.pin_order,
          polarity: !!conf.polarity,
        },
        syntheticBox: added && box ? [box.x, box.y, box.width, box.height] : null,
      });
      if (added) syncLocalSymbolMeta(state, components[components.length - 1]);
    }
    const cfg = raw.checkConfig && typeof raw.checkConfig === 'object' ? raw.checkConfig : {};
    const confirms = raw.confirmations && typeof raw.confirmations === 'object' ? raw.confirmations : {};
    state.localSymbols = localSymbols;
    state.nextLocalIndex = Math.max(10000, nextLocal);
    return {
      components,
      checkConfig: {
        source: String(cfg.source ?? ''),
        output: String(cfg.output ?? ''),
        frequency: String(cfg.frequency ?? '1000'),
        amplitude: String(cfg.amplitude ?? '1'),
        waveform: String(cfg.waveform || 'sine'),
      },
      confirmations: {
        ground: !!confirms.ground,
        junction: !!confirms.junction,
        reviewed: !!confirms.reviewed,
      },
      notes: String(raw.notes || ''),
    };
  }
  function boolFlag(value) {
    return value === true || value === 1 || value === '1' || value === 'true';
  }
  function allPinsAssigned(component, expectedCount) {
    const pins = component?.pins || [];
    if (pins.length < expectedCount) return false;
    return pins.slice(0, expectedCount).every(pin => String(pin.net || '').trim());
  }
  function originalUncertaintyIssues(state) {
    return state.model.issues.filter(issue => issue.kind !== 'graph_issue' && issue.kind !== 'warning');
  }
  function issueResolvedLocally(state, issue, editBy, origBy) {
    const compId = String(issue.component || '').toUpperCase();
    const comp = compId ? editBy.get(compId) : null;
    const origComp = compId ? origBy.get(compId) : null;
    const kind = issue.kind;
    const reason = resolved => resolved;
    if (kind === 'ground_contact') {
      const done = !!state.draft.confirmations?.ground;
      return { resolved: done, reason: done ? 'Ground connections confirmed.' : 'Ground connection confirmation is still required.' };
    }
    if (kind === 'ambiguous_pin_junction') {
      const done = !!state.draft.confirmations?.junction;
      return { resolved: done, reason: done ? 'Junction/pin ambiguity confirmed.' : 'Junction/pin ambiguity confirmation is still required.' };
    }
    if (compId && !comp) return { resolved: true, reason: 'Component removed from the corrected graph.' };
    if (kind === 'missing_value') {
      const done = !!comp && !['', '?'].includes(String(comp.value || '').trim());
      return { resolved: done, reason: done ? 'Value entered.' : 'Value is still missing.' };
    }
    if (kind === 'missing_contact') {
      const done = !!comp && allPinsAssigned(comp, kindInfo(comp.kind).pins.length);
      return { resolved: done, reason: done ? 'All expected pins are connected.' : 'A pin or net is still unassigned.' };
    }
    if (kind === 'unsupported_active_symbol' || kind === 'uncertain_orientation') {
      const originalSymbol = state.model.symbols.find(sym => String(sym.id).toUpperCase() === compId);
      const req = originalSymbol ? requiredConfirmationsForSymbol(originalSymbol) : { orientation: true, pin_order: true, polarity: false };
      const needed = ['orientation', 'pin_order', 'polarity'].filter(flag => req[flag]);
      const done = !!comp && needed.every(flag => comp.confirmations?.[flag]);
      return { resolved: done, reason: done ? 'Pin orientation/polarity confirmed.' : 'Pin orientation/polarity confirmation is still required.' };
    }
    const done = !!state.draft.confirmations?.reviewed;
    return { resolved: done, reason: done ? 'Reviewed and confirmed.' : 'Review confirmation is still required.' };
  }
  function localDiff(state) {
    const original = state.original || createDraftFromModel(state.model);
    const edited = state.draft;
    const origBy = new Map();
    for (const comp of original.components || []) if (comp.originalId) origBy.set(comp.originalId.toUpperCase(), comp);
    const editBy = new Map();
    const added = [];
    for (const comp of edited.components || []) {
      const oid = comp.originalId ? comp.originalId.toUpperCase() : '';
      if (!oid || !origBy.has(oid)) {
        added.push({ id: comp.id, kind: comp.kind, value: comp.value, component: comp, symbolIndex: comp.symbolIndex });
      } else editBy.set(oid, comp);
    }
    const deleted = [];
    for (const [oid, comp] of origBy.entries()) {
      if (!editBy.has(oid)) deleted.push({ id: comp.id, kind: comp.kind, value: comp.value, originalId: oid, symbolIndex: comp.symbolIndex });
    }
    const changedValues = [];
    const changedConnections = [];
    const changedTypes = [];
    const changedIds = new Set();
    for (const [oid, oldComp] of origBy.entries()) {
      const newComp = editBy.get(oid);
      if (!newComp) continue;
      const oldValue = String(oldComp.value ?? '?').trim() || '?';
      const newValue = String(newComp.value ?? '?').trim() || '?';
      if (oldValue !== newValue) {
        changedValues.push({ component: oldComp.id, originalId: oid, from: oldValue, to: newValue, symbolIndex: newComp.symbolIndex });
        changedIds.add(newComp.symbolIndex);
      }
      if (String(oldComp.kind).toUpperCase() !== String(newComp.kind).toUpperCase() || String(oldComp.id).toUpperCase() !== String(newComp.id).toUpperCase()) {
        changedTypes.push({ component: oldComp.id, originalId: oid, from: `${oldComp.id} (${oldComp.kind})`, to: `${newComp.id} (${newComp.kind})`, symbolIndex: newComp.symbolIndex });
        changedIds.add(newComp.symbolIndex);
      }
      const oldPins = oldComp.pins || [], newPins = newComp.pins || [];
      const len = Math.max(oldPins.length, newPins.length);
      for (let index = 0; index < len; index++) {
        const oldNet = String(oldPins[index]?.net || '').trim();
        const newNet = String(newPins[index]?.net || '').trim();
        if (oldNet !== newNet) {
          changedConnections.push({ component: oldComp.id, originalId: oid, pin: newPins[index]?.label || oldPins[index]?.label || `Pin ${index + 1}`, from: oldNet, to: newNet, symbolIndex: newComp.symbolIndex });
          changedIds.add(newComp.symbolIndex);
        }
      }
    }
    const resolved = [];
    const remaining = [];
    for (const issue of originalUncertaintyIssues(state)) {
      const status = issueResolvedLocally(state, issue, editBy, origBy);
      const entry = { ...issue, resolution: status.reason };
      if (status.resolved) resolved.push(entry); else remaining.push(entry);
    }
    return {
      added_components: added,
      deleted_components: deleted,
      changed_values: changedValues,
      changed_connections: changedConnections,
      changed_types: changedTypes,
      resolved_uncertainties: resolved,
      remaining_issues: remaining,
      added_symbol_indexes: added.map(item => item.symbolIndex),
      deleted_symbol_indexes: deleted.map(item => item.symbolIndex),
      changed_symbol_indexes: [...changedIds],
      counts: {
        added: added.length, deleted: deleted.length, changed_values: changedValues.length,
        changed_connections: changedConnections.length, changed_types: changedTypes.length,
        resolved_uncertainties: resolved.length, remaining_issues: remaining.length,
      },
    };
  }
  function addDraftComponent(state) {
    const used = new Set((state.draft.components || []).map(comp => String(comp.id).toUpperCase()));
    let n = 1;
    while (used.has(`R${n}`)) n++;
    const id = `R${n}`;
    const symbolIndex = state.nextLocalIndex++;
    const box = nextSyntheticBox(state);
    const pseudo = pseudoSymbolFor(state, symbolIndex, box, id, 'R', 'resistor');
    state.localSymbols.set(symbolIndex, pseudo);
    const component = {
      symbolIndex, originalId: null, added: true, id, kind: 'R', type: 'resistor',
      detectedClass: 'added', detectedKind: 'R', value: '?', score: null, pageBbox: null,
      pins: kindInfo('R').pins.map(label => ({
        label, net: '', detected: false, detectedName: '', point: null, svgPoint: null,
        side: '', contactConfidence: null,
      })),
      extraContacts: [], flags: {}, issues: [], uncertain: false,
      confirmations: { orientation: false, pin_order: false, polarity: false },
      syntheticBox: box,
    };
    commitDraftEdit(state, draft => {
      draft.components.push(component);
      normalizeCheckConfig(draft);
    }, { selectSymbolIndex: symbolIndex });
    return component;
  }
  function deleteDraftComponent(state, symbolIndex) {
    const component = findDraftComponent(state, symbolIndex);
    if (!component) return;
    if (typeof confirm === 'function' && !confirm(`Remove ${component.id} from the local draft?`)) return;
    if (state.selection?.type === 'component' && state.selection.index === symbolIndex) state.selection = null;
    commitDraftEdit(state, draft => {
      draft.components = draft.components.filter(comp => comp.symbolIndex !== symbolIndex);
      normalizeCheckConfig(draft);
    });
  }
  function commitComponentConfirmation(state, symbolIndex, flag, checked) {
    if (!['orientation', 'pin_order', 'polarity'].includes(flag)) return;
    const component = findDraftComponent(state, symbolIndex);
    if (!component || !!component.confirmations?.[flag] === !!checked) return;
    commitDraftEdit(state, draft => {
      const target = draft.components.find(comp => comp.symbolIndex === symbolIndex);
      if (!target) return;
      target.confirmations = { ...(target.confirmations || {}), [flag]: !!checked };
    }, { refreshOverlay: true });
  }
  function commitFigureConfirmation(state, flag, checked) {
    if (!['ground', 'junction', 'reviewed'].includes(flag)) return;
    if (!!state.draft.confirmations?.[flag] === !!checked) return;
    commitDraftEdit(state, draft => {
      draft.confirmations = { ...(draft.confirmations || {}), [flag]: !!checked };
    }, { refreshOverlay: true });
  }
  function currentFigureStatus(state) {
    if (state.persistent?.id && state.persistent.status) return state.persistent.status;
    return state.dirty ? 'editing' : 'incomplete';
  }
  function componentRemainingReview(state, symbol, component, remainingComponents) {
    if (!symbol?.uncertain) return false;
    const id = String(symbol.id || '').toUpperCase();
    if (remainingComponents.has(id)) return true;
    if (symbol.isGround) return false;
    if (!component) return false;
    const req = requiredConfirmationsForSymbol(symbol);
    if (['orientation', 'pin_order', 'polarity'].some(flag => req[flag] && !component.confirmations?.[flag])) return true;
    if (!allPinsAssigned(component, kindInfo(component.kind).pins.length)) return true;
    if (!['', '?'].includes(String(component.value || '').trim())) return false;
    return true;
  }

  /* ---------- Section and figure HTML ---------- */
  function symbolOptionsHtml(state, selectedSymbolIndex) {
    const options = selectableSymbols(state).map(symbol => {
      const label = `${componentDisplayId(state, symbol)} · ${componentClassLabel(state, symbol)}${symbol.score != null ? ' · ' + componentScore(symbol) : ''}${symbol.added ? ' (added)' : ''}${symbol.isGround ? ' (ground)' : ''}`;
      return `<option value="${symbol.index}" ${selectedSymbolIndex === symbol.index ? 'selected' : ''}>${escR(label)}</option>`;
    });
    return options.length ? options.join('') : '<option value="" disabled>No components detected</option>';
  }
  function figureHtml(state) {
    const figure = state.figure, model = state.model, page = model.pageInfo;
    const index = state.index;
    const title = model.title || (model.figureLabel ? `Raster review · ${model.figureLabel}` : 'Incomplete raster figure');
    const pageLabel = model.page ? `Page ${model.page}` : 'Page not linked';
    const warningsId = `rasterWarnings${index}`;
    const status = currentFigureStatus(state);
    return `<section class="card raster-review" data-raster-index="${index}" data-raster-title="${escR(title)}" aria-labelledby="rasterTitle${index}" tabindex="-1">
      <div class="spread raster-head">
        <div class="raster-head-main">
          <div class="tag">Incomplete raster figure · staff review only</div>
          <h2 id="rasterTitle${index}">${escR(title)}</h2>
          <small>${escR(pageLabel)}${model.figureLabel ? ' · ' + escR(model.figureLabel) : ''} · ${escR(model.counts.symbols)} detected symbols · ${escR(model.counts.wires)} wire segments · ${escR(model.counts.junctions)} junctions</small>
        </div>
        <div class="row raster-status-row" aria-label="Figure status">
          <span class="pill ${statusPillClass(status)}" data-raster-header-status>${escR(statusLabel(status))}</span>
          <span class="raster-badge">Review only</span>
          <span class="raster-badge" data-raster-simulation-badge>${status === 'ready_for_review' || status === 'instructor_approved' ? 'Backend validated' : 'Not simulated'}</span>
          <span class="raster-badge">No auto-grading</span>
        </div>
      </div>
      ${model.reason ? `<details class="note warn raster-reason"><summary>Manual review required — why this figure is incomplete</summary><p>${escR(model.reason)}</p></details>` : ''}
      ${model.warnings.length ? `<details class="raster-warnings" id="${warningsId}"><summary>Detection warnings (${model.warnings.length})</summary><ul>${model.warnings.map(w => `<li>${escR(w)}</li>`).join('')}</ul></details>` : ''}
      <div class="raster-layout">
        <div class="raster-viewer-pane">
          <div class="raster-toolbar" role="toolbar" aria-label="Raster figure controls">
            <div class="raster-toolbar-group" role="group" aria-label="View mode">
              <button type="button" class="small raster-tool-btn ${state.viewMode === 'original' ? 'active' : ''}" data-raster-view="original" aria-pressed="${state.viewMode === 'original'}">Original</button>
              <button type="button" class="small raster-tool-btn ${state.viewMode === 'overlay' ? 'active' : ''}" data-raster-view="overlay" aria-pressed="${state.viewMode === 'overlay'}">Overlay</button>
            </div>
            <div class="raster-toolbar-group" role="group" aria-label="Zoom and display">
              <button type="button" class="small alt raster-tool-btn" data-raster-zoom="out" aria-label="Zoom out" title="Zoom out">−</button>
              <span class="raster-zoom-label" data-raster-zoom-label aria-live="polite" aria-label="Current zoom">100%</span>
              <button type="button" class="small alt raster-tool-btn" data-raster-zoom="in" aria-label="Zoom in" title="Zoom in">+</button>
              <button type="button" class="small alt raster-tool-btn" data-raster-fit title="Fit the full PDF page">Fit page</button>
              <button type="button" class="small alt raster-tool-btn" data-raster-fit-figure title="Fit the detected figure crop">Figure</button>
              <button type="button" class="small alt raster-tool-btn" data-raster-fullscreen aria-pressed="false">Fullscreen</button>
            </div>
            <div class="raster-toolbar-group raster-layers" role="group" aria-label="Overlay layers">
              ${['components:Components', 'wires:Wires', 'junctions:Junctions', 'pins:Pins', 'labels:Labels', 'flags:Review flags'].map(item => {
                const [key, label] = item.split(':');
                return `<label class="raster-layer"><input type="checkbox" data-raster-layer="${key}" ${state.layers[key] ? 'checked' : ''}>${escR(label)}</label>`;
              }).join('')}
            </div>
            <div class="raster-toolbar-meta"><small>${escR(page.width)} × ${escR(page.height)} pt · PDF coordinates</small></div>
          </div>
          <div class="raster-compare-bar">
            <span class="raster-compare-label">Graph view</span>
            <div class="raster-compare-tabs" role="group" aria-label="Compare original, edited and differences">
              ${[['original', 'Original'], ['edited', 'Edited'], ['differences', 'Differences']].map(([mode, label]) => `<button type="button" class="alt small raster-compare-btn ${state.compareView === mode ? 'active' : ''}" data-raster-compare-view="${mode}" aria-pressed="${state.compareView === mode}">${label}</button>`).join('')}
            </div>
            <small data-raster-compare-note>${state.compareView === 'original' ? 'Showing the original detected graph (read-only). Local edits are preserved in the Edited view.' : state.compareView === 'differences' ? 'Showing differences: added (+), changed (~), deleted (DEL) and remaining issues.' : 'Showing the current edited graph from the local draft.'}</small>
          </div>
          <div class="raster-viewport" data-raster-viewport tabindex="0" role="region" aria-label="Interactive overlay for ${escR(title)}. Use plus and minus to zoom, arrow keys to pan, 0 to fit.">
            <div class="raster-canvas-fallback" data-raster-fallback>Original page preview will load locally…</div>
            <div class="raster-canvas" data-raster-canvas>
              <img class="raster-page-img" data-raster-image alt="" hidden draggable="false">
              <svg class="raster-overlay" data-raster-overlay viewBox="0 0 ${escR(page.width)} ${escR(page.height)}" preserveAspectRatio="none" role="group" aria-label="Detected components, wires, junctions and review flags">${overlayContentHtml(state)}</svg>
            </div>
            <div class="raster-tooltip" data-raster-tooltip hidden></div>
          </div>
          <div class="raster-preview-bar" data-raster-preview-bar role="status" aria-live="polite">${previewBarHtml(state)}</div>
          <div class="raster-legend" aria-label="Overlay legend">
            <span><i class="raster-legend-box" aria-hidden="true"></i>Detected component</span>
            <span><i class="raster-legend-box is-uncertain" aria-hidden="true"></i>Needs review (dashed + !)</span>
            <span><i class="raster-legend-line" aria-hidden="true"></i>Wire segment</span>
            <span><i class="raster-legend-dot" aria-hidden="true"></i>Junction</span>
            <span><i class="raster-legend-pin" aria-hidden="true"></i>Pin / contact</span>
          </div>
        </div>
        <aside class="raster-side" aria-label="Detected figure details and local correction">
          <section class="raster-panel raster-persistent-panel" data-raster-persistent>${persistentPanelHtml(state)}</section>
          <section class="raster-panel raster-diff-panel" data-raster-diff-panel ${state.compareView === 'differences' ? '' : 'hidden'}>${state.compareView === 'differences' ? diffPanelHtml(state) : ''}</section>
          <section class="raster-panel raster-summary-panel">
            <div class="spread"><h3>Detected figure</h3><span class="raster-badge" data-raster-summary-status>${escR(statusLabel(status))}</span></div>
            <div class="raster-stats" data-raster-stats>${statsHtml(state)}</div>
            <div class="row raster-edit-actions" role="group" aria-label="Local draft history">
              <button type="button" class="alt small" data-raster-undo disabled>Undo</button>
              <button type="button" class="alt small" data-raster-redo disabled>Redo</button>
              <button type="button" class="alt small" data-raster-reset disabled>Reset changes</button>
              <button type="button" class="alt small" data-raster-add-component>+ Add component</button>
              <span class="raster-badge" data-raster-dirty-badge>No local edits</span>
            </div>
            <div data-raster-figure-confirms>${figureConfirmationsHtml(state)}</div>
          </section>
          <section class="raster-panel raster-inspect-panel">
            <div class="spread"><h3>Component details</h3><small>Hover or select</small></div>
            <label class="raster-component-select-label">Inspect component
              <select data-raster-component-select aria-label="Inspect a detected component">${symbolOptionsHtml(state, state.selection?.type === 'component' ? state.selection.index : null)}</select>
            </label>
            <div class="raster-details" data-raster-details>${detailsHtml(state)}</div>
          </section>
          <section class="raster-panel raster-issues-panel">
            <div class="spread"><h3>Detected uncertainties</h3><span class="raster-badge">${model.issues.length}</span></div>
            <p class="sm">Original raster cues. Selecting one highlights its component where linked.</p>
            <div class="raster-issue-list" data-raster-issues>${issuesHtml(state)}</div>
          </section>
          <section class="raster-panel raster-check-panel">
            <div class="spread"><h3>Local draft check</h3><span class="raster-badge">Simulation only</span></div>
            <p class="sm">Corrected rows can be checked with ngspice through the existing local resolve endpoint. This check does not validate, save, approve or enable auto-grading for the figure; use the persistent review draft panel for the official backend validation and approval workflow.</p>
            <div class="raster-check-config" data-raster-check-config>${checkConfigHtml(state)}</div>
            <div class="row raster-check-actions">
              <button type="button" class="small" data-raster-check>Check draft with ngspice</button>
            </div>
            <div class="raster-check-result" data-raster-check-result role="status" aria-live="polite">${checkResultHtml(state)}</div>
          </section>
          <div class="note raster-backend-note"><b>Server draft workflow</b><p>Use Save to server in the Persistent review draft panel to store this figure as a private instructor draft. Backend validation is mandatory before explicit instructor approval; nothing is published, auto-graded or added to a lab automatically.</p></div>
        </aside>
      </div>
    </section>`;
  }

  function statsHtml(state) {
    const c = state.model.counts;
    const diff = localDiff(state);
    const remainingIds = new Set(diff.remaining_issues.map(issue => String(issue.component || '').toUpperCase()).filter(Boolean));
    const unresolvedCount = state.model.symbols.filter(symbol => componentRemainingReview(
      state, symbol, symbol.isGround ? null : findDraftComponent(state, symbol.index), remainingIds
    )).length;
    const missingPins = state.draft.components.reduce((total, comp) => total + comp.pins.filter(pin => !String(pin.net || '').trim()).length, 0);
    return `<div class="raster-stat"><b>${state.draft.components.length}</b><span>components</span></div>
      <div class="raster-stat"><b>${c.grounds}</b><span>grounds</span></div>
      <div class="raster-stat"><b>${c.wires}</b><span>wires</span></div>
      <div class="raster-stat"><b>${c.junctions}</b><span>junctions</span></div>
      <div class="raster-stat"><b>${unresolvedCount}</b><span>need review</span></div>
      <div class="raster-stat"><b>${missingPins}</b><span>unassigned pins</span></div>`;
  }

  function overlayContentHtml(state) {
    const page = state.model.pageInfo;
    const layers = state.layers;
    const selected = state.selection || {};
    const selectedSymbol = selected.type === 'component' ? selected.index : null;
    const selectedWire = selected.type === 'wire' ? selected.index : null;
    const selectedJunction = selected.type === 'junction' ? selected.index : null;
    const compareMode = state.compareView || 'edited';
    const diff = localDiff(state);
    const remainingComponents = new Set(
      diff.remaining_issues.map(issue => String(issue.component || '').toUpperCase()).filter(Boolean)
    );
    const originalDraft = compareMode === 'original' || compareMode === 'differences' ? createDraftFromModel(state.model) : null;
    const renderItems = [];
    const addItem = (component, symbol, extra = {}) => {
      if (!component || !symbol) return;
      const deleted = !!extra.deleted;
      const added = !!component.added && !deleted;
      const changed = compareMode !== 'original' && !deleted && !added && diff.changed_symbol_indexes.includes(symbol.index);
      const id = String(component.id || symbol.id || '');
      const kind = String(component.kind || symbol.kind || '');
      const clsLabel = component.added
        ? (KIND_INFO[kind]?.label || component.type || 'Component')
        : (symbol.isGround ? 'Ground symbol' : (KIND_INFO[kind]?.label || classLabelFor(symbol.kind, symbol.detectedClass)));
      const uncertain = compareMode === 'original'
        ? !!symbol.uncertain
        : (deleted ? false : componentRemainingReview(state, symbol, component, remainingComponents));
      const score = component.added ? null : symbol.score;
      const box = symbol.isGround ? symbol.svgBox : (component.syntheticBox && symbol.added
        ? { x: component.syntheticBox[0], y: component.syntheticBox[1], width: component.syntheticBox[2], height: component.syntheticBox[3] }
        : symbol.svgBox);
      renderItems.push({ component, symbol, deleted, added, changed, id, kind, clsLabel, uncertain, score, box });
    };
    if (compareMode === 'original') {
      for (const symbol of state.model.symbols) {
        if (symbol.isGround) continue;
        const comp = originalDraft.components.find(item => item.symbolIndex === symbol.index);
        if (comp) addItem(comp, symbol);
      }
    } else {
      for (const component of state.draft.components) {
        const symbol = modelSymbolFor(state, component.symbolIndex);
        if (symbol) addItem(component, symbol);
      }
      if (compareMode === 'differences') {
        for (const deleted of diff.deleted_components) {
          const symbol = state.model.symbols.find(item => item.index === deleted.symbolIndex)
            || state.model.symbols.find(item => String(item.id).toUpperCase() === String(deleted.id).toUpperCase());
          if (!symbol) continue;
          const comp = originalDraft.components.find(item => item.symbolIndex === symbol.index)
            || { ...symbol, originalId: symbol.id, id: symbol.id, kind: symbol.kind, added: false, pins: [] };
          addItem(comp, symbol, { deleted: true });
        }
      }
    }
    for (const ground of state.model.symbols.filter(symbol => symbol.isGround)) {
      addItem({ id: ground.id, kind: 'G', added: false, originalId: ground.id, pins: [] }, ground);
    }
    const parts = [];
    const wireLayer = !layers.wires ? ' style="display:none"' : '';
    if (state.model.wires.length) {
      parts.push(`<g data-layer="wires"${wireLayer}>${state.model.wires.map(wire => {
        const points = wire.points.map(point => `${fmtNum(point[0], 2)},${fmtNum(point[1], 2)}`).join(' ');
        const cls = `raster-wire-group${selectedWire === wire.index ? ' is-selected' : ''}`;
        const label = `Wire segment ${wire.index + 1}${wire.confidence != null ? ' · confidence ' + wire.confidence.toFixed(2) : ''}`;
        return `<g class="${cls}" data-wire-index="${wire.index}" aria-label="${escR(label)}"><polyline class="raster-wire" points="${points}"/><polyline class="raster-wire-hit" points="${points}"/></g>`;
      }).join('')}</g>`);
    }
    const junctionLayer = !layers.junctions ? ' style="display:none"' : '';
    if (state.model.junctions.length) {
      parts.push(`<g data-layer="junctions"${junctionLayer}>${state.model.junctions.map(junction => {
        const [x, y] = junction.point;
        const unverified = junction.verified === false;
        const cls = `raster-junction${unverified ? ' is-unverified' : ''}${selectedJunction === junction.index ? ' is-selected' : ''}`;
        const tee = junction.kind === 'tee';
        const shape = tee
          ? `<circle class="raster-junction-ring" cx="${fmtNum(x)}" cy="${fmtNum(y)}" r="3.1"/><path class="raster-junction-mark" d="M ${fmtNum(x - 1.7)} ${fmtNum(y)} H ${fmtNum(x + 1.7)} M ${fmtNum(x)} ${fmtNum(y - 1.7)} V ${fmtNum(y + 1.7)}"/>`
          : `<circle class="raster-junction-ring" cx="${fmtNum(x)}" cy="${fmtNum(y)}" r="2.8"/><circle class="raster-junction-mark" cx="${fmtNum(x)}" cy="${fmtNum(y)}" r="1.05"/>`;
        const label = `Junction ${junction.index + 1} · ${junction.kind} · ${junction.verified ? 'verified' : 'unverified'}`;
        return `<g class="${cls}" data-junction-index="${junction.index}" aria-label="${escR(label)}">${shape}${unverified ? `<text class="raster-junction-q" x="${fmtNum(x + 3.4)}" y="${fmtNum(y - 2.6)}">?</text>` : ''}</g>`;
      }).join('')}</g>`);
    }
    const pinLayerStyle = !layers.pins ? ' style="display:none"' : '';
    const pinParts = [];
    for (const item of renderItems) {
      if (item.symbol.isGround || item.deleted) continue;
      const { component, symbol, id, added } = item;
      const pins = component.pins || [];
      pins.forEach((pin, pinIndex) => {
        const svgPoint = pin.svgPoint || symbol.graphPins?.[pinIndex]?.svgPoint;
        if (!svgPoint) return;
        const [x, y] = svgPoint;
        const selectedPin = selectedSymbol === symbol.index;
        pinParts.push(`<g class="raster-pin${selectedPin ? ' is-selected' : ''}" data-pin-symbol="${symbol.index}" data-pin-index="${pinIndex}" aria-label="${escR(`${id} ${pin.label} · net ${pin.net || 'unassigned'}`)}"><circle class="raster-pin-dot" cx="${fmtNum(x)}" cy="${fmtNum(y)}" r="${selectedPin ? 2.3 : 1.7}"/></g>`);
      });
      if (added) continue;
      const mapped = new Set((symbol.graphPins || []).map(pin => pin.contactIndex).filter(v => v != null));
      for (const contact of symbol.extraContacts || []) {
        if (!contact.svgPoint || mapped.has(contact.index)) continue;
        const [x, y] = contact.svgPoint;
        pinParts.push(`<g class="raster-extra-contact${selectedSymbol === symbol.index ? ' is-selected' : ''}" data-extra-contact-symbol="${symbol.index}" aria-label="${escR(`${id} extra detected contact ${contact.side || ''}`)}"><rect x="${fmtNum(x - 1.8)}" y="${fmtNum(y - 1.8)}" width="3.6" height="3.6" rx="0.6"/></g>`);
      }
    }
    if (pinParts.length) parts.push(`<g data-layer="pins"${pinLayerStyle}>${pinParts.join('')}</g>`);

    const componentStyle = !layers.components ? ' style="display:none"' : '';
    const componentParts = renderItems.map(item => {
      const box = item.box;
      if (!box) return '';
      const { component, symbol, id, clsLabel, uncertain, score, added, changed, deleted } = item;
      const cls = `raster-symbol${symbol.isGround ? ' is-ground' : ''}${uncertain ? ' is-uncertain' : ''}${selectedSymbol === symbol.index ? ' is-selected' : ''}${added ? ' is-added' : ''}${changed ? ' is-changed' : ''}${deleted ? ' is-deleted' : ''}`;
      const pad = 2.2;
      const label = `${deleted ? 'Deleted ' : added ? 'Added ' : ''}${id} · ${clsLabel}${score != null ? ' · score ' + componentScore(symbol) : ''}${uncertain ? ' · needs review' : ''}${changed ? ' · changed' : ''}${deleted ? ' · deleted in edited graph' : ''}`;
      return `<g class="${cls}" data-symbol-index="${symbol.index}" data-symbol-id="${escR(id)}" tabindex="0" role="button" aria-label="${escR(label)}" aria-pressed="${selectedSymbol === symbol.index}">
        <rect class="raster-symbol-hit" x="${fmtNum(box.x - pad)}" y="${fmtNum(box.y - pad)}" width="${fmtNum(box.width + pad * 2)}" height="${fmtNum(box.height + pad * 2)}" fill="transparent"/>
        <rect class="raster-symbol-box" x="${fmtNum(box.x)}" y="${fmtNum(box.y)}" width="${fmtNum(box.width)}" height="${fmtNum(box.height)}" rx="1.4"/>
      </g>`;
    }).filter(Boolean);
    if (componentParts.length) parts.push(`<g data-layer="components"${componentStyle}>${componentParts.join('')}</g>`);

    const labelStyle = !layers.labels ? ' style="display:none"' : '';
    const labelParts = [];
    for (const item of renderItems) {
      const box = item.box;
      if (!box) continue;
      const { symbol, id, changed, added, deleted } = item;
      let prefix = '';
      if (compareMode === 'differences') {
        if (deleted) prefix = 'DEL ';
        else if (added) prefix = '+ ';
        else if (changed) prefix = '~ ';
      }
      const textLabel = `${prefix}${id}`;
      const labelY = box.y > 5 ? box.y - 1.8 : box.y + box.height + 4.2;
      labelParts.push(`<text class="raster-symbol-label${selectedSymbol === symbol.index ? ' is-selected' : ''}" data-label-symbol="${symbol.index}" x="${fmtNum(box.x)}" y="${fmtNum(labelY)}" text-anchor="start">${escR(textLabel)}</text>`);
    }
    for (const graphLabel of state.model.labels) {
      if (!graphLabel.bbox) continue;
      const box = graphLabel.bbox;
      labelParts.push(`<text class="raster-graph-label" x="${fmtNum(box.x + box.width / 2)}" y="${fmtNum(box.y + box.height / 2)}" text-anchor="middle">${escR(graphLabel.text)}</text>`);
    }
    if (labelParts.length) parts.push(`<g data-layer="labels"${labelStyle}>${labelParts.join('')}</g>`);

    const flagStyle = !layers.flags ? ' style="display:none"' : '';
    const flagParts = [];
    for (const item of renderItems) {
      if (!item.uncertain || !item.box || item.deleted) continue;
      const box = item.box;
      const r = 3.3;
      const cx = box.x + box.width - 1.5;
      const cy = box.y + 1.5;
      flagParts.push(`<g class="raster-uncertain-flag" data-flag-symbol="${item.symbol.index}" aria-hidden="true"><circle cx="${fmtNum(cx)}" cy="${fmtNum(cy)}" r="${r}"/><text x="${fmtNum(cx)}" y="${fmtNum(cy + 1.15)}" text-anchor="middle">!</text></g>`);
    }
    if (flagParts.length) parts.push(`<g data-layer="flags"${flagStyle}>${flagParts.join('')}</g>`);
    return parts.join('');
  }

  function previewBarHtml(state) {
    const model = state.model, preview = state.preview;
    const page = model.page;
    if (preview.status === 'loading') {
      return `<div class="inline-loading raster-loading"><span class="spinner" aria-hidden="true"></span><span>${escR(preview.message || `Rendering original page ${page ?? ''} locally…`)}</span><button type="button" class="alt small review-cancel" data-raster-preview-cancel>Cancel</button></div>`;
    }
    if (preview.status === 'error') {
      return `<div class="note warn raster-missing" role="alert"><b>Original page preview failed</b><p>${escR(preview.message || 'Could not render the original page.')}</p><div class="row review-missing-actions">${typeof importSource !== 'undefined' && importSource && page ? '<button type="button" class="alt small" data-raster-preview-retry>Try again</button>' : ''}${page ? `<label class="raster-file-button">Choose same PDF<input type="file" accept=".pdf,image/*" aria-label="Choose the same handout PDF to preview the original page" data-raster-preview-file></label>` : ''}</div></div>`;
    }
    if (preview.status === 'cancelled') {
      return `<div class="note raster-missing"><b>Preview loading cancelled</b><p>${escR(preview.message || 'Original preview was cancelled. The interactive overlay is still available.')}</p><div class="row review-missing-actions">${typeof importSource !== 'undefined' && importSource && page ? '<button type="button" class="alt small" data-raster-preview-retry>Try again</button>' : ''}${page ? `<label class="raster-file-button">Choose same PDF<input type="file" accept=".pdf,image/*" aria-label="Choose the same handout PDF to preview the original page" data-raster-preview-file></label>` : ''}</div></div>`;
    }
    if (preview.status === 'missing') {
      return `<div class="note warn raster-missing" role="status"><b>Original page preview unavailable</b><p>${escR(preview.message || 'Select the same PDF document again to load the original page preview.')}</p>${page ? `<div class="row review-missing-actions"><label class="raster-file-button">Choose same PDF<input type="file" accept=".pdf,image/*" aria-label="Choose the same handout PDF to preview the original page" data-raster-preview-file></label></div>` : ''}</div>`;
    }
    if (preview.status === 'ready') {
      return `<small>Original handout page ${escR(page ?? '—')} preview loaded locally. Overlay uses PDF page coordinates (${escR(model.pageInfo.width)} × ${escR(model.pageInfo.height)} pt).</small>`;
    }
    return '<small>Preparing the original page preview…</small>';
  }
  function fallbackText(state) {
    const preview = state.preview;
    if (preview.status === 'loading') return `Loading page ${state.model.page ?? ''} preview…`;
    if (preview.status === 'error') return 'Preview unavailable — overlay on blank page';
    if (preview.status === 'cancelled') return 'Preview cancelled — overlay on blank page';
    if (preview.status === 'missing') return 'Preview unavailable — overlay on blank page';
    return 'Preview will load locally…';
  }

  function pinsHtmlFor(state, symbol, draft) {
    const info = kindInfo(draft ? draft.kind : symbol.kind);
    if (symbol.isGround) {
      return `<p class="sm">Ground symbol only — not a SPICE component. Assign net 0 to component pins to anchor ground.</p>`;
    }
    const pins = draft?.pins || [];
    return `<div class="raster-pin-list">${info.pins.map((label, index) => {
      const pin = pins[index] || { label, net: '', detected: false };
      const detected = !!pin.detected;
      const meta = detected
        ? `Detected${pin.side ? ' · ' + pin.side : ''}${pin.contactConfidence != null ? ' · score ' + fmtNum(pin.contactConfidence) : ''}`
        : 'Missing pin — assign a net';
      return `<div class="raster-pin-row">
        <div class="raster-pin-head"><b>${escR(label)}</b><span class="raster-pin-state ${detected ? 'is-detected' : 'is-missing'}">${escR(meta)}</span></div>
        <div class="raster-pin-net"><span>Net:</span> <code>${escR(pin.net || 'unassigned')}</code></div>
      </div>`;
    }).join('')}</div>`;
  }
  function flagsListHtml(items) {
    if (!items.length) return '';
    return `<ul class="raster-flag-list">${items.map(item => `<li>${escR(item)}</li>`).join('')}</ul>`;
  }
  function detailsHtml(state) {
    const selection = state.selection;
    if (!selection) {
      return `<div class="raster-details-empty"><p class="sm">Select a component box, a component from the list, or a warning to inspect its detection evidence and local draft pins.</p><p class="sm">Ground symbols and wires are also inspectable from the overlay.</p></div>`;
    }
    if (selection.type === 'wire') {
      const wire = state.model.wires.find(item => item.index === selection.index);
      if (!wire) return '<p class="sm">Select a component or wire from the overlay.</p>';
      const evidence = wire.evidence.map(item => String(item?.kind || '')).filter(Boolean);
      return `<div class="raster-detail-block"><div class="spread"><b>Wire segment #${wire.index + 1}</b><span class="raster-badge">${wire.confidence != null ? 'score ' + fmtNum(wire.confidence) : 'score not reported'}</span></div>
        <dl class="raster-kv"><div><dt>Points</dt><dd>${wire.points.length}</dd></div><div><dt>Evidence</dt><dd>${escR(evidence.join(', ') || 'not reported')}</dd></div></dl>
        <p class="sm">Wire confidence is supplied by the raster extractor and does not verify the connection.</p></div>`;
    }
    if (selection.type === 'junction') {
      const junction = state.model.junctions.find(item => item.index === selection.index);
      if (!junction) return '<p class="sm">Select a component or junction from the overlay.</p>';
      return `<div class="raster-detail-block"><div class="spread"><b>Junction #${junction.index + 1}</b><span class="raster-badge">${escR(junction.kind)}</span></div>
        <dl class="raster-kv"><div><dt>Status</dt><dd>${junction.verified ? 'Verified dot/tee' : 'Unverified — check junction'}</dd></div><div><dt>PDF point</dt><dd>${junction.pdfPoint ? escR(`(${fmtNum(junction.pdfPoint[0])}, ${fmtNum(junction.pdfPoint[1])})`) : '—'}</dd></div></dl></div>`;
    }
    const symbol = modelSymbolFor(state, selection.index);
    if (!symbol) return '<p class="sm">Select a component box or choose one from the list.</p>';
    const draft = !symbol.isGround ? findDraftComponent(state, symbol.index) : null;
    const id = draft?.id || symbol.id;
    const classLabel = componentClassLabel(state, symbol);
    const box = symbol.pageBbox ? `[${symbol.pageBbox.map(v => fmtNum(v, 2)).join(', ')}]` : (draft?.syntheticBox ? `synthetic [${draft.syntheticBox.map(v => fmtNum(v, 1)).join(', ')}]` : 'not reported');
    const issueItems = (draft?.issues || symbol.issues || []).map(issue => issue.message);
    const flags = [];
    const rawFlags = draft?.flags || symbol.flags || {};
    for (const [key, value] of Object.entries(rawFlags)) if (value) flags.push(humanizeFlag(key));
    if (symbol.score != null && symbol.score < 0.7) flags.push(`Low reported score (${componentScore(symbol)})`);
    const deletedFromDraft = !symbol.isGround && !draft;
    return `<div class="raster-detail-block">
      <div class="spread"><b>${escR(id)}</b><span class="raster-badge">${escR(classLabel)}${symbol.added ? ' · added' : ''}</span></div>
      <dl class="raster-kv">
        <div><dt>Detected class</dt><dd>${escR(symbol.added ? 'added in local draft' : (symbol.detectedClass || 'not reported'))}</dd></div>
        <div><dt>Confidence score</dt><dd>${escR(symbol.added ? 'not applicable' : componentScore(symbol))}</dd></div>
        <div><dt>Detected ID</dt><dd>${escR(symbol.added ? '— (added)' : symbol.id)}</dd></div>
        <div><dt>Page box (pt)</dt><dd><code>${escR(box)}</code></dd></div>
      </dl>
      ${deletedFromDraft ? '<div class="note warn sm">Removed from the local draft. Use Undo or revert a revision to restore it.</div>' : ''}
      ${!deletedFromDraft && symbol.uncertain ? `<p class="raster-review-note"><span class="raster-badge warn">Needs review</span> Detected as uncertain by the raster pass.</p>` : (!deletedFromDraft ? '<p class="sm">No component-specific uncertainty flag was reported.</p>' : '')}
      ${flags.length ? `<div class="raster-subsection"><b>Flags</b>${flagsListHtml(flags)}</div>` : ''}
      ${issueItems.length ? `<div class="raster-subsection"><b>Reported issues</b>${flagsListHtml(issueItems)}</div>` : ''}
      ${draft ? editorHtml(state, symbol, draft) : (symbol.isGround ? pinsHtmlFor(state, symbol, draft) : pinsHtmlFor(state, symbol, null))}
      ${symbol.contacts?.length ? `<div class="raster-subsection"><b>Detected contacts</b><ul class="raster-contact-list">${symbol.contacts.map(contact => `<li>${escR(contact.side || 'contact')} · score ${contact.confidence != null ? fmtNum(contact.confidence) : '—'} · page (${fmtNum(contact.pdfPoint?.[0])}, ${fmtNum(contact.pdfPoint?.[1])})${contact.index != null && symbol.extraContacts?.some(extra => extra.index === contact.index) ? ' · extra contact not mapped to a pin' : ''}</li>`).join('')}</ul></div>` : ''}
    </div>`;
  }
  function humanizeFlag(key) {
    const map = {
      orientation_uncertain: 'Orientation uncertain', pin_order_uncertain: 'Pin order uncertain',
      polarity_uncertain: 'Polarity uncertain', partial_contacts: 'Partial contacts',
      inferred: 'Inferred symbol',
    };
    return map[key] || humanizeKind(key);
  }
  const KIND_ORDER = ['R', 'C', 'L', 'D', 'V', 'I', 'Q', 'M', 'E'];
  function valuePlaceholder(kind) {
    const map = {
      R: 'e.g. 1k, 4.7k, 220', C: 'e.g. 10u, 100n', L: 'e.g. 10m',
      V: 'DC value e.g. 5', I: 'e.g. 1m', D: 'model e.g. DGEN or D1N4148',
      Q: 'model e.g. QNPN or QPNP', M: 'model e.g. MN or MP', E: 'gain e.g. 100k',
    };
    return map[kind] || 'value or model';
  }
  function draftNetOptions(state) {
    const seen = new Set(['0']);
    const nets = ['0'];
    for (const component of state.draft.components) {
      for (const pin of component.pins) {
        const net = String(pin.net || '').trim();
        if (!net) continue;
        const key = /^(gnd|ground)$/i.test(net) ? '0' : net;
        if (!seen.has(key) && /^[A-Za-z0-9_]{1,20}$/.test(key)) { seen.add(key); nets.push(key); }
      }
    }
    return nets;
  }
  const CONFIRM_LABELS = {
    orientation: 'Orientation verified against the handout',
    pin_order: 'Pin order verified against the handout',
    polarity: 'Polarity verified against the handout',
  };
  function editorHtml(state, symbol, draft) {
    const info = kindInfo(draft.kind);
    const nets = draftNetOptions(state);
    const pinRows = draft.pins.map((pin, pinIndex) => {
      const label = info.pins[pinIndex] || pin.label || `Pin ${pinIndex + 1}`;
      const detectedMeta = pin.detected
        ? `Detected${pin.side ? ' · ' + pin.side : ''}${pin.contactConfidence != null ? ' · score ' + fmtNum(pin.contactConfidence) : ''}`
        : 'Missing pin — assign a net';
      const invalid = pin.net && !/^(gnd|ground|[A-Za-z0-9_]{1,20})$/i.test(pin.net);
      return `<div class="raster-edit-pin">
        <div class="raster-edit-pin-head"><b>${escR(label)}</b><span class="raster-pin-state ${pin.detected ? 'is-detected' : 'is-missing'}">${escR(detectedMeta)}</span></div>
        <label>Net / connection<input data-raster-edit-field="pin" data-raster-pin-index="${pinIndex}" list="rasterNets${state.index}" value="${escR(pin.net || '')}" placeholder="e.g. out, n1 or 0" autocomplete="off" spellcheck="false" aria-label="${escR(`${label} net for ${draft.id}`)}" ${invalid ? 'aria-invalid="true"' : ''}></label>
        ${invalid ? '<small class="raster-edit-invalid">Use 1–20 letters, digits or underscores, or 0 for ground.</small>' : ''}
      </div>`;
    }).join('');
    const required = requiredConfirmationsForSymbol(symbol);
    const requiredFlags = ['orientation', 'pin_order', 'polarity'].filter(flag => required[flag]);
    const confirmHtml = requiredFlags.length
      ? `<fieldset class="raster-confirm-set"><legend>Review confirmations</legend>${requiredFlags.map(flag => `<label class="raster-confirm"><input type="checkbox" data-raster-confirm="${flag}" ${draft.confirmations?.[flag] ? 'checked' : ''}> ${escR(CONFIRM_LABELS[flag])}</label>`).join('')}</fieldset>`
      : '<p class="raster-editor-hint">No orientation or pin-order confirmation flag was reported for this component.</p>';
    return `<div class="raster-editor" data-raster-editor="${symbol.index}">
      <div class="spread"><b>Local correction</b><span class="raster-badge">Local draft only</span></div>
      <div class="raster-editor-grid">
        <label>Component ID<input value="${escR(draft.id)}" readonly aria-label="Current SPICE component ID"></label>
        <label>Type<select data-raster-edit-field="kind" aria-label="Component type for ${escR(draft.id)}">${KIND_ORDER.map(kind => `<option value="${kind}" ${kind === draft.kind ? 'selected' : ''}>${escR(kind)} · ${escR(kindInfo(kind).label)}</option>`).join('')}</select></label>
      </div>
      <label>Value or model<input data-raster-edit-field="value" value="${escR(draft.value === '?' ? '' : draft.value)}" placeholder="${escR(draft.value === '?' ? 'Missing — ' + valuePlaceholder(draft.kind) : valuePlaceholder(draft.kind))}" autocomplete="off" spellcheck="false" aria-label="Value or model for ${escR(draft.id)}"></label>
      <p class="raster-editor-hint">Press Enter or leave a field to update the local draft. Type changes update the SPICE ID prefix; values and pin nets are kept in history.</p>
      <div class="raster-edit-pins">${pinRows}</div>
      ${confirmHtml}
      <div class="actions raster-editor-actions">
        <button type="button" class="alt small" data-raster-delete-component>Remove component</button>
        ${draft.added ? '<span class="raster-badge">Added in local draft</span>' : ''}
      </div>
      <datalist id="rasterNets${state.index}">${nets.map(net => `<option value="${escR(net)}">${net === '0' ? 'ground' : escR(net)}</option>`).join('')}</datalist>
      ${draft.extraContacts?.length ? `<p class="raster-editor-hint">${escR(draft.extraContacts.length)} extra detected contact${draft.extraContacts.length === 1 ? '' : 's'} shown as hollow squares; not assigned to a pin automatically.</p>` : ''}
    </div>`;
  }
  function figureConfirmationsHtml(state) {
    const required = figureRequirements(state);
    const flags = ['ground', 'junction', 'reviewed'].filter(flag => required[flag]);
    if (!flags.length) return '';
    const labels = {
      ground: 'Ground symbol contacts verified against the handout',
      junction: 'Junction / ambiguous pin assignment verified',
      reviewed: 'Remaining detection notes reviewed against the handout',
    };
    return `<div class="raster-figure-confirms">
      <b>Figure confirmations</b>
      ${flags.map(flag => `<label class="raster-confirm"><input type="checkbox" data-raster-figure-confirm="${flag}" ${state.draft.confirmations?.[flag] ? 'checked' : ''}> ${escR(labels[flag])}</label>`).join('')}
    </div>`;
  }
  function issuesHtml(state) {
    if (!state.model.issues.length) return '<p class="sm">No uncertainty entries were supplied with this payload.</p>';
    return state.model.issues.map(issue => {
      const kindLabel = humanizeKind(issue.kind);
      const linked = issue.symbolIndex != null && modelSymbolFor(state, issue.symbolIndex);
      const componentLabel = linked ? componentDisplayId(state, linked) : (issue.component || '');
      const content = `<span class="raster-issue-kind">${escR(kindLabel)}</span>${componentLabel ? `<span class="raster-issue-component">${escR(componentLabel)}</span>` : '<span class="raster-issue-component is-global">Figure level</span>'}<span class="raster-issue-message">${escR(issue.message)}</span>`;
      if (linked) {
        return `<button type="button" class="raster-issue-btn" data-raster-issue="${issue.index}" aria-label="${escR(`Inspect ${componentLabel}: ${issue.message}`)}">${content}</button>`;
      }
      return `<div class="raster-issue-row">${content}</div>`;
    }).join('');
  }
  function checkConfigHtml(state) {
    const config = state.draft.checkConfig || {};
    const sources = state.draft.components.filter(component => component.kind === 'V').map(component => component.id);
    const nets = [];
    for (const component of state.draft.components) {
      for (const pin of component.pins) {
        const net = String(pin.net || '').trim();
        if (net && net !== '0' && /^[A-Za-z0-9_]{1,20}$/.test(net) && !nets.some(n => n.toLowerCase() === net.toLowerCase())) nets.push(net);
      }
    }
    const sourceOptions = sources.length
      ? sources.map(id => `<option value="${escR(id)}" ${String(config.source || '').toUpperCase() === id.toUpperCase() ? 'selected' : ''}>${escR(id)}</option>`).join('')
      : '<option value="">No voltage source in draft</option>';
    const outputOptions = nets.length
      ? nets.map(net => `<option value="${escR(net)}" ${String(config.output || '').toLowerCase() === net.toLowerCase() ? 'selected' : ''}>${escR(net)}</option>`).join('')
      : '<option value="">No connected nets in draft</option>';
    return `<div class="pair raster-check-pair">
      <label>Drive source<select data-raster-check-field="source" ${sources.length ? '' : 'disabled'}>${sourceOptions}</select></label>
      <label>Output node<select data-raster-check-field="output" ${nets.length ? '' : 'disabled'}>${outputOptions}</select></label>
      <label>Drive frequency (Hz)<input data-raster-check-field="frequency" value="${escR(config.frequency ?? '1000')}" inputmode="decimal" autocomplete="off"></label>
      <label>Peak amplitude (V)<input data-raster-check-field="amplitude" value="${escR(config.amplitude ?? '1')}" inputmode="decimal" autocomplete="off"></label>
    </div>`;
  }
  function checkResultHtml(state) {
    const check = state.check;
    if (!check || check.status === 'idle') return '';
    if (check.status === 'stale') return check.message ? `<div class="note raster-check-stale">${escR(check.message)}</div>` : '';
    if (check.status === 'loading') {
      return `<div class="inline-loading raster-loading"><span class="spinner" aria-hidden="true"></span><span>${escR(check.message || 'Checking the local draft with backend ngspice…')}</span><button type="button" class="alt small review-cancel" data-raster-check-cancel>Cancel</button></div>`;
    }
    if (check.status === 'cancelled') {
      return `<div class="note raster-check-stale"><b>Local check cancelled</b><p>${escR(check.message || 'Draft edits were kept and were not simulated.')}</p><div class="row review-status-actions"><button type="button" class="alt small" data-raster-check>Retry check</button></div></div>`;
    }
    if (check.status === 'error') {
      return `<div class="note warn" role="alert"><b>${escR(check.title || 'Local draft check failed')}</b><p>${escR(check.message || 'Could not complete the local check. Your draft edits were kept.')}</p><div class="row review-status-actions"><button type="button" class="alt small" data-raster-check>Retry check</button><button type="button" class="text small" data-raster-check-dismiss>Dismiss</button></div></div>`;
    }
    if (check.status === 'invalid') {
      return `<div class="note warn" role="alert"><b>Check the local draft first</b><ul>${(check.errors || []).map(error => `<li>${escR(error)}</li>`).join('')}</ul></div>`;
    }
    if (check.status === 'result') {
      const result = check.result || {};
      const warnings = Array.isArray(result.warnings) ? result.warnings.map(String) : [];
      const missing = Array.isArray(result.missing) ? result.missing.map(String) : [];
      if (result.ok) {
        const sim = result.simulation || {};
        return `<div class="note raster-check-ok"><b>Local draft check: simulated by ngspice</b><p>These corrected rows simulated locally. Draft only — not saved or approved; auto-grading remains unavailable, and simulation does not verify the wiring.</p>
          <div class="quad raster-check-tiles">${['dc', 'vpp', 'gain', 'phase'].map(key => `<div class="tile"><small>${escR(key.toUpperCase())}</small><b>${Number.isFinite(Number(sim[key])) ? Number(Number(sim[key]).toPrecision(5)) : '—'}</b></div>`).join('')}</div>
          ${warnings.length ? `<div class="raster-subsection"><b>Backend notes</b><ul>${warnings.map(w => `<li>${escR(w)}</li>`).join('')}</ul></div>` : ''}</div>`;
      }
      if (missing.length) {
        return `<div class="note warn"><b>Backend still needs values</b><p>${escR(missing.join(', '))}</p><p>Not simulated. Fix the listed items and run the check again.</p>${warnings.length ? `<ul>${warnings.map(w => `<li>${escR(w)}</li>`).join('')}</ul>` : ''}</div>`;
      }
      return `<div class="note warn"><b>Not simulated</b><p>The backend rejected the current local draft. No simulation result was produced.</p>${warnings.length ? `<ul>${warnings.map(w => `<li>${escR(w)}</li>`).join('')}</ul>` : ''}</div>`;
    }
    return '';
  }

  /* ---------- DOM updates ---------- */
  function updatePreviewDom(state) {
    const dom = state.dom;
    if (!dom?.root) return;
    const preview = state.preview;
    const img = dom.image;
    if (img) {
      if (preview.status === 'ready' && preview.src) {
        const src = 'data:image/png;base64,' + preview.src;
        if (img.getAttribute('src') !== src) img.src = src;
        img.alt = `Original handout page ${state.model.page ?? ''}`;
        img.hidden = false;
      } else {
        img.hidden = true;
        img.removeAttribute('src');
      }
    }
    if (dom.fallback) {
      dom.fallback.hidden = preview.status === 'ready';
      dom.fallback.textContent = fallbackText(state);
    }
    if (dom.previewBar) {
      dom.previewBar.innerHTML = previewBarHtml(state);
    }
  }
  function applyPreviewReady(state, src) {
    state.preview = { ...state.preview, status: 'ready', message: '', src };
    updatePreviewDom(state);
  }
  function updatePreviewUi(state) {
    updatePreviewDom(state);
  }
  function loadPreview(state, options = {}) {
    const importedData = state.importRef;
    const page = state.model.page;
    if (!Number.isInteger(page) || page <= 0) {
      state.preview = { status: 'missing', message: 'No source page is linked to this figure. The overlay remains available without a page preview.', token: (state.preview.token || 0) + 1, src: '' };
      updatePreviewUi(state);
      return;
    }
    const cached = importedData?.pagePreviews?.[page];
    if (cached) {
      applyPreviewReady(state, cached);
      return;
    }
    if (!options.force && (state.preview.status === 'error' || state.preview.status === 'cancelled')) {
      updatePreviewUi(state);
      return;
    }
    const source = typeof importSource !== 'undefined' ? importSource : null;
    if (!source) {
      state.preview = { status: 'missing', message: 'Select the same PDF document again to load the original page preview. Pin/overlay inspection still works.', token: (state.preview.token || 0) + 1, src: '' };
      updatePreviewUi(state);
      return;
    }
    const token = (state.preview.token || 0) + 1;
    state.preview = { status: 'loading', message: `Rendering original page ${page} locally…`, token, src: '' };
    updatePreviewUi(state);
    const pageRequest = (typeof api === 'function' && typeof formData === 'function')
      ? api('studio/preview', formData(source, { page }))
      : Promise.reject(new Error('Preview API is not available.'));
    pageRequest.then(data => {
      if (token !== state.preview.token || state.importRef !== importedData) return;
      if (!state.dom?.root?.isConnected) return;
      importedData.pagePreviews = importedData.pagePreviews || {};
      importedData.pagePreviews[page] = data.preview;
      applyPreviewReady(state, data.preview);
      for (const other of activeStateList(importedData)) {
        if (other === state || other.model.page !== page) continue;
        if (other.preview.status === 'ready') continue;
        other.preview = { status: 'ready', message: '', token: (other.preview.token || 0) + 1, src: data.preview };
        applyPreviewReady(other, data.preview);
      }
    }).catch(error => {
      if (token !== state.preview.token || state.importRef !== importedData) return;
      state.preview = { status: 'error', message: error?.message || 'Could not render the original page.', token, src: '' };
      updatePreviewUi(state);
    });
  }
  function cancelPreview(state) {
    state.preview.token = (state.preview.token || 0) + 1;
    state.preview = { status: 'cancelled', message: 'Preview loading cancelled. The interactive overlay is still available.', token: state.preview.token, src: '' };
    updatePreviewUi(state);
  }
  function attachPreviewFile(state, file) {
    if (!file) return;
    try {
      if (typeof setPreviewSourceFile === 'function') setPreviewSourceFile(file);
      else if (typeof importSource !== 'undefined') importSource = file;
    } catch (_) {}
    for (const other of activeStateList(state.importRef)) {
      const cached = state.importRef?.pagePreviews?.[other.model.page];
      if (cached) applyPreviewReady(other, cached);
      else {
        other.preview = { status: 'idle', message: '', token: (other.preview.token || 0) + 1, src: '' };
        loadPreview(other, { force: true });
      }
    }
    if (!state.importRef?.incomplete_figures) return;
  }
  function refreshOverlay(state) {
    const dom = state.dom;
    if (!dom?.overlay) return;
    dom.overlay.innerHTML = overlayContentHtml(state);
    applyLayerVisibility(state);
    applyViewMode(state);
    updateStatsDom(state);
    refreshComparePanel(state);
  }
  function applyLayerVisibility(state) {
    const dom = state.dom;
    if (!dom?.overlay) return;
    dom.overlay.querySelectorAll('[data-layer]').forEach(layer => {
      const key = layer.getAttribute('data-layer');
      layer.style.display = state.layers[key] === false ? 'none' : '';
    });
    dom.overlay.classList.toggle('hide-flags', state.layers.flags === false);
  }
  function applyViewMode(state) {
    const dom = state.dom;
    if (!dom?.root) return;
    if (dom.overlay) {
      dom.overlay.style.display = state.viewMode === 'original' ? 'none' : '';
      dom.overlay.setAttribute('aria-hidden', state.viewMode === 'original' ? 'true' : 'false');
    }
    dom.root.querySelectorAll('[data-raster-view]').forEach(btn => {
      const active = btn.getAttribute('data-raster-view') === state.viewMode;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }
  function updateStatsDom(state) {
    const root = state.dom?.root;
    if (!root) return;
    const stats = root.querySelector('[data-raster-stats]');
    if (stats) stats.innerHTML = statsHtml(state);
  }
  function updateSelectionClasses(state) {
    const dom = state.dom;
    if (!dom?.overlay) return;
    const selection = state.selection || {};
    dom.overlay.querySelectorAll('.is-selected').forEach(el => el.classList.remove('is-selected'));
    dom.overlay.querySelectorAll('[data-symbol-index]').forEach(el => el.setAttribute('aria-pressed', 'false'));
    if (selection.type === 'component') {
      dom.overlay.querySelectorAll(`[data-symbol-index="${selection.index}"]`).forEach(el => {
        el.classList.add('is-selected');
        el.setAttribute('aria-pressed', 'true');
      });
      dom.overlay.querySelectorAll(`[data-pin-symbol="${selection.index}"]`).forEach(el => el.classList.add('is-selected'));
      dom.overlay.querySelectorAll(`[data-extra-contact-symbol="${selection.index}"]`).forEach(el => el.classList.add('is-selected'));
      dom.overlay.querySelectorAll(`[data-label-symbol="${selection.index}"]`).forEach(el => el.classList.add('is-selected'));
    } else if (selection.type === 'wire') {
      dom.overlay.querySelectorAll(`[data-wire-index="${selection.index}"]`).forEach(el => el.classList.add('is-selected'));
    } else if (selection.type === 'junction') {
      dom.overlay.querySelectorAll(`[data-junction-index="${selection.index}"]`).forEach(el => el.classList.add('is-selected'));
    }
  }
  function refreshSidePanels(state) {
    const root = state.dom?.root;
    if (!root) return;
    const select = root.querySelector('[data-raster-component-select]');
    if (select) {
      const selected = state.selection?.type === 'component' ? state.selection.index : null;
      select.innerHTML = symbolOptionsHtml(state, selected);
      select.value = selected != null ? String(selected) : '';
    }
    const details = root.querySelector('[data-raster-details]');
    if (details) details.innerHTML = detailsHtml(state);
    const issues = root.querySelector('[data-raster-issues]');
    if (issues) issues.innerHTML = issuesHtml(state);
    const confirms = root.querySelector('[data-raster-figure-confirms]');
    if (confirms) confirms.innerHTML = figureConfirmationsHtml(state);
    const config = root.querySelector('[data-raster-check-config]');
    if (config) config.innerHTML = checkConfigHtml(state);
    renderCheck(state);
    renderPersistentPanel(state);
    refreshComparePanel(state);
    syncDirty(state);
    updateStatsDom(state);
  }
  function renderCheck(state) {
    const root = state.dom?.root;
    if (!root) return;
    const result = root.querySelector('[data-raster-check-result]');
    if (result) result.innerHTML = checkResultHtml(state);
    const button = root.querySelector('[data-raster-check]');
    if (button) {
      const busy = state.check.status === 'loading';
      if (typeof setButtonBusy === 'function') {
        if (button.dataset.rasterBusy === '1' && !busy) setButtonBusy(button, false);
        if (busy) { if (button.dataset.rasterBusy !== '1') { setButtonBusy(button, true, 'Checking…'); button.dataset.rasterBusy = '1'; } }
      } else {
        button.disabled = busy;
        if (button.dataset.rasterBusy === '1' && !busy) delete button.dataset.rasterBusy;
        if (busy) button.dataset.rasterBusy = '1';
      }
      if (!busy) delete button.dataset.rasterBusy;
      else button.dataset.rasterBusy = '1';
    }
  }
  function renderDetails(state) {
    const root = state.dom?.root;
    if (!root) return;
    const details = root.querySelector('[data-raster-details]');
    if (details) details.innerHTML = detailsHtml(state);
  }
  function selectSymbol(state, index, options = {}) {
    const symbol = modelSymbolFor(state, index);
    if (!symbol) return;
    state.selection = { type: 'component', index };
    updateSelectionClasses(state);
    renderDetails(state);
    if (state.dom?.componentSelect) state.dom.componentSelect.value = String(index);
    hideTooltip(state);
    if (options.focusDetails) {
      const details = state.dom?.root?.querySelector('[data-raster-details]');
      if (details) {
        details.setAttribute('tabindex', '-1');
        try { details.focus({ preventScroll: true }); } catch (_) {}
      }
    }
  }
  function selectWire(state, index) {
    state.selection = { type: 'wire', index };
    updateSelectionClasses(state);
    renderDetails(state);
    if (state.dom?.componentSelect) state.dom.componentSelect.value = '';
    hideTooltip(state);
  }
  function selectJunction(state, index) {
    state.selection = { type: 'junction', index };
    updateSelectionClasses(state);
    renderDetails(state);
    if (state.dom?.componentSelect) state.dom.componentSelect.value = '';
    hideTooltip(state);
  }

  /* ---------- Zoom, pan, fit, fullscreen ---------- */
  function viewportSize(state) {
    const viewport = state.dom?.viewport;
    if (!viewport) return { w: 0, h: 0 };
    return { w: viewport.clientWidth || 0, h: viewport.clientHeight || 0 };
  }
  function clampPan(state) {
    const viewport = state.dom?.viewport;
    if (!viewport) return;
    const vw = viewport.clientWidth || 0, vh = viewport.clientHeight || 0;
    const cw = state.base.w * state.zoom, ch = state.base.h * state.zoom;
    if (cw <= vw) state.tx = (vw - cw) / 2;
    else state.tx = Math.min(0, Math.max(vw - cw, state.tx));
    if (ch <= vh) state.ty = (vh - ch) / 2;
    else state.ty = Math.min(0, Math.max(vh - ch, state.ty));
  }
  function applyTransform(state) {
    const dom = state.dom;
    if (!dom?.canvas) return;
    dom.canvas.style.transform = `translate(${fmtNum(state.tx, 3)}px, ${fmtNum(state.ty, 3)}px) scale(${fmtNum(state.zoom, 4)})`;
    if (dom.zoomLabel) dom.zoomLabel.textContent = `${Math.round(state.zoom * 100)}%`;
    if (dom.viewport) dom.viewport.classList.toggle('is-zoomed', state.zoom > 1.001);
    if (dom.overlay && state.base?.w > 0 && state.model?.pageInfo) {
      const desired = 11 * Math.min(1.6, Math.pow(Math.max(1, state.zoom), 0.22));
      const units = desired * state.model.pageInfo.width / (state.base.w * state.zoom);
      dom.overlay.style.setProperty('--raster-label-size', `${fmtNum(Math.max(2.2, units), 3)}px`);
      dom.overlay.style.setProperty('--raster-flag-size', `${fmtNum(Math.max(1.2, units * 0.42), 3)}px`);
    }
  }
  function layoutViewport(state, options = {}) {
    const viewport = state.dom?.viewport;
    if (!viewport) return;
    const vw = viewport.clientWidth || 0, vh = viewport.clientHeight || 0;
    if (vw <= 0 || vh <= 0) return;
    const page = state.model.pageInfo;
    const oldBase = state.base && state.base.w > 0 ? { ...state.base } : null;
    const oldViewport = state.viewportSize ? { ...state.viewportSize } : { w: vw, h: vh };
    let cx = 0.5, cy = 0.5;
    if (oldBase && state.zoom > 1.001 && state.base.w > 0 && state.base.h > 0) {
      cx = ((oldViewport.w / 2 - state.tx) / state.base.w) / state.zoom;
      cy = ((oldViewport.h / 2 - state.ty) / state.base.h) / state.zoom;
    }
    const padding = 12;
    const fitScale = Math.max(0.01, Math.min((vw - padding * 2) / page.width, (vh - padding * 2) / page.height));
    const baseW = Math.max(40, page.width * fitScale);
    const baseH = Math.max(40, page.height * fitScale);
    state.base = { w: baseW, h: baseH };
    state.viewportSize = { w: vw, h: vh };
    if (state.dom?.canvas) {
      state.dom.canvas.style.width = `${fmtNum(baseW, 2)}px`;
      state.dom.canvas.style.height = `${fmtNum(baseH, 2)}px`;
    }
    if (state.autoFit === 'figure' && state.model.figureBox) {
      state.viewInitialized = true;
      fitFigure(state);
      return;
    }
    if (state.autoFit === 'page' || !state.viewInitialized) {
      state.viewInitialized = true;
      state.zoom = 1;
      state.tx = (vw - baseW) / 2;
      state.ty = (vh - baseH) / 2;
      clampPan(state);
      applyTransform(state);
      return;
    }
    if (state.zoom <= 1.001) {
      state.zoom = 1;
      state.tx = (vw - baseW) / 2;
      state.ty = (vh - baseH) / 2;
    } else if (oldBase) {
      state.tx = vw / 2 - cx * baseW * state.zoom;
      state.ty = vh / 2 - cy * baseH * state.zoom;
    }
    clampPan(state);
    applyTransform(state);
  }
  function scheduleLayout(state) {
    if (state.layoutPending) return;
    state.layoutPending = true;
    const run = () => {
      state.layoutPending = false;
      if (!state.dom?.root?.isConnected) return;
      layoutViewport(state);
    };
    if (typeof requestAnimationFrame === 'function') state.layoutRaf = requestAnimationFrame(run);
    else setTimeout(run, 0);
  }
  function fitView(state) {
    if (!state.base || state.base.w <= 0) layoutViewport(state);
    state.autoFit = 'page';
    const { w, h } = viewportSize(state);
    state.zoom = 1;
    if (state.base.w > 0 && w > 0) {
      state.tx = (w - state.base.w) / 2;
      state.ty = (h - state.base.h) / 2;
    }
    clampPan(state);
    applyTransform(state);
  }
  function fitFigure(state) {
    if (!state.base || state.base.w <= 0) layoutViewport(state);
    const viewport = state.dom?.viewport;
    const box = state.model.figureBox;
    if (!viewport || !box || state.base.w <= 0) { fitView(state); return; }
    state.autoFit = 'figure';
    const vw = viewport.clientWidth || 0, vh = viewport.clientHeight || 0;
    if (vw <= 0 || vh <= 0) return;
    const page = state.model.pageInfo;
    const scale = state.base.w / page.width;
    const padding = 14;
    const zoom = Math.max(0.75, Math.min(6, Math.min((vw - padding * 2) / (box.width * scale), (vh - padding * 2) / (box.height * scale))));
    const centerX = (box.x + box.width / 2) * scale;
    const centerY = (box.y + box.height / 2) * scale;
    state.zoom = zoom;
    state.tx = vw / 2 - centerX * zoom;
    state.ty = vh / 2 - centerY * zoom;
    clampPan(state);
    applyTransform(state);
  }
  function setZoom(state, nextZoom, anchorX = null, anchorY = null) {
    const viewport = state.dom?.viewport;
    if (!viewport) return;
    const vw = viewport.clientWidth || 0, vh = viewport.clientHeight || 0;
    const previous = state.zoom;
    const next = Math.max(0.75, Math.min(6, nextZoom));
    if (Math.abs(next - previous) < 0.0001) return;
    if (!state.base || state.base.w <= 0) layoutViewport(state);
    if (!state.base || state.base.w <= 0) return;
    state.autoFit = null;
    const ax = anchorX == null ? vw / 2 : anchorX;
    const ay = anchorY == null ? vh / 2 : anchorY;
    const pointX = (ax - state.tx) / previous;
    const pointY = (ay - state.ty) / previous;
    state.zoom = next;
    state.tx = ax - pointX * next;
    state.ty = ay - pointY * next;
    clampPan(state);
    applyTransform(state);
  }
  function panBy(state, dx, dy) {
    if (state.zoom <= 1.001) return;
    state.autoFit = null;
    state.tx += dx;
    state.ty += dy;
    clampPan(state);
    applyTransform(state);
  }
  function toggleFullscreen(state, force = null) {
    const next = force == null ? !state.fullscreen : !!force;
    if (next) {
      for (const other of allStates) {
        if (other !== state && other.fullscreen) {
          other.fullscreen = false;
          if (other.dom?.root) {
            other.dom.root.classList.remove('is-fullscreen');
            const btn = other.dom.root.querySelector('[data-raster-fullscreen]');
            if (btn) { btn.textContent = 'Fullscreen'; btn.setAttribute('aria-pressed', 'false'); }
          }
        }
      }
      state.previousFocus = document.activeElement;
    }
    state.fullscreen = next;
    const root = state.dom?.root;
    if (!root) return;
    root.classList.toggle('is-fullscreen', next);
    document.body.classList.toggle('raster-fullscreen-open', [...allStates].some(s => s.fullscreen));
    const btn = root.querySelector('[data-raster-fullscreen]');
    if (btn) {
      btn.textContent = next ? 'Exit fullscreen' : 'Fullscreen';
      btn.setAttribute('aria-pressed', next ? 'true' : 'false');
      btn.setAttribute('aria-label', next ? 'Exit fullscreen' : 'Fullscreen');
    }
    if (next) {
      const viewport = state.dom?.viewport;
      if (viewport) {
        try { viewport.focus({ preventScroll: true }); } catch (_) {}
      }
    } else if (state.previousFocus && state.previousFocus.isConnected) {
      try { state.previousFocus.focus({ preventScroll: true }); } catch (_) {}
    }
    state.previousFocus = null;
    scheduleLayout(state);
    requestAnimationFrame(() => scheduleLayout(state));
  }

  /* ---------- Tooltip ---------- */
  function tooltipTextFor(target) {
    const symbolEl = target.closest?.('[data-symbol-index]');
    if (symbolEl) {
      const index = Number(symbolEl.getAttribute('data-symbol-index'));
      return { type: 'symbol', index };
    }
    const wireEl = target.closest?.('[data-wire-index]');
    if (wireEl) return { type: 'wire', index: Number(wireEl.getAttribute('data-wire-index')) };
    const junctionEl = target.closest?.('[data-junction-index]');
    if (junctionEl) return { type: 'junction', index: Number(junctionEl.getAttribute('data-junction-index')) };
    return null;
  }
  function tooltipLineFor(state, info) {
    if (!info) return '';
    if (info.type === 'symbol') {
      const symbol = modelSymbolFor(state, info.index);
      if (!symbol) return '';
      const draft = !symbol.isGround ? findDraftComponent(state, symbol.index) : null;
      const id = draft?.id || symbol.id;
      const cls = componentClassLabel(state, symbol);
      const lines = [`${id} · ${cls}`, `Score: ${componentScore(symbol)}${symbol.uncertain ? ' · Needs review (!)' : ''}`];
      if (draft) lines.push(`${draft.pins.filter(pin => String(pin.net || '').trim()).length}/${draft.pins.length} pins assigned`);
      lines.push(symbol.isGround ? 'Ground symbol' : 'Click to inspect details');
      return lines.join('\n');
    }
    if (info.type === 'wire') {
      const wire = state.model.wires.find(item => item.index === info.index);
      if (!wire) return '';
      return `Wire segment #${wire.index + 1}\nConfidence: ${wire.confidence != null ? fmtNum(wire.confidence) : 'not reported'}\nClick for details`;
    }
    if (info.type === 'junction') {
      const junction = state.model.junctions.find(item => item.index === info.index);
      if (!junction) return '';
      return `Junction #${junction.index + 1}\nKind: ${junction.kind}\n${junction.verified ? 'Verified' : 'Unverified — check'} · Click for details`;
    }
    return '';
  }
  function showTooltip(state, clientX, clientY, target) {
    const tooltip = state.dom?.tooltip, viewport = state.dom?.viewport;
    if (!tooltip || !viewport) return;
    const info = target ? tooltipTextFor(target) : null;
    const text = tooltipLineFor(state, info);
    if (!text) return hideTooltip(state);
    tooltip.textContent = text;
    tooltip.hidden = false;
    const rect = viewport.getBoundingClientRect();
    const maxLeft = Math.max(8, rect.width - tooltip.offsetWidth - 8);
    const maxTop = Math.max(8, rect.height - tooltip.offsetHeight - 8);
    const left = Math.min(maxLeft, Math.max(8, clientX - rect.left + 12));
    const top = Math.min(maxTop, Math.max(8, clientY - rect.top + 12));
    tooltip.style.left = `${fmtNum(left, 0)}px`;
    tooltip.style.top = `${fmtNum(top, 0)}px`;
  }
  function hideTooltip(state) {
    const tooltip = state.dom?.tooltip;
    if (tooltip) tooltip.hidden = true;
  }

  /* ---------- Local draft check via existing backend resolve endpoint ---------- */
  function refreshDraftPanels(state) {
    refreshOverlay(state);
    refreshSidePanels(state);
    applyLayerVisibility(state);
    applyViewMode(state);
  }
  function commitComponentField(state, symbolIndex, field, rawValue) {
    const component = findDraftComponent(state, symbolIndex);
    if (!component) return;
    if (field === 'kind') {
      const kind = String(rawValue || '').toUpperCase();
      if (!KIND_INFO[kind] || kind === 'G' || kind === component.kind) return;
      commitDraftEdit(state, draft => {
        const target = draft.components.find(item => item.symbolIndex === symbolIndex);
        if (!target) return;
        target.kind = kind;
        target.type = KIND_TO_CLASS[kind] || kind;
        target.id = nextUniqueId(kind, target.id, draft.components, symbolIndex);
        updatePinsForKind(target, kind);
        normalizeCheckConfig(draft);
      }, { selectSymbolIndex: symbolIndex });
      return;
    }
    if (field === 'value') {
      const value = String(rawValue ?? '').trim() || '?';
      if (value === component.value) return;
      commitDraftEdit(state, draft => {
        const target = draft.components.find(item => item.symbolIndex === symbolIndex);
        if (target) target.value = value;
      });
      return;
    }
    if (field === 'pin') {
      const match = /^pin:(\d+)$/.exec(String(rawValue?.field || ''));
      const pinIndex = Number(rawValue?.index);
      if (!rawValue || !Number.isInteger(pinIndex)) return;
      let net = String(rawValue.net ?? '').trim();
      if (/^(gnd|ground)$/i.test(net)) net = '0';
      const current = component.pins[pinIndex]?.net ?? '';
      if (net === current) return;
      commitDraftEdit(state, draft => {
        const target = draft.components.find(item => item.symbolIndex === symbolIndex);
        if (target?.pins[pinIndex]) target.pins[pinIndex].net = net;
        normalizeCheckConfig(draft);
      });
    }
  }
  function normalizeCheckConfig(draft) {
    const config = draft.checkConfig || (draft.checkConfig = { source: '', output: '', frequency: '1000', amplitude: '1' });
    const sources = draft.components.filter(component => component.kind === 'V').map(component => component.id);
    if (!sources.some(id => id.toUpperCase() === String(config.source || '').toUpperCase())) {
      config.source = sources[0] || '';
    }
    const nets = [];
    for (const component of draft.components) {
      for (const pin of component.pins) {
        const net = String(pin.net || '').trim();
        if (net && net !== '0' && /^[A-Za-z0-9_]{1,20}$/.test(net) && !nets.some(n => n.toLowerCase() === net.toLowerCase())) nets.push(net);
      }
    }
    if (!nets.some(net => net.toLowerCase() === String(config.output || '').toLowerCase())) {
      config.output = nets[0] || '';
    }
  }
  function commitCheckConfigField(state, field, value) {
    if (!['source', 'output', 'frequency', 'amplitude'].includes(field)) return;
    commitDraftEdit(state, draft => {
      draft.checkConfig = { ...(draft.checkConfig || {}), [field]: String(value ?? '').trim() };
    }, { refreshOverlay: false });
  }
  function runLocalCheck(state) {
    if (state.check.status === 'loading') return;
    const composed = composeDraftNetlist(state.draft);
    if (!composed.ok) {
      state.check.token = (state.check.token || 0) + 1;
      state.check = {
        status: 'invalid', message: 'Fix the local draft before running ngspice.',
        errors: composed.errors, token: state.check.token, result: null, title: '',
      };
      renderCheck(state);
      return;
    }
    const token = (state.check.token || 0) + 1;
    state.check = { status: 'loading', message: 'Checking the local draft with backend ngspice…', token, result: null, errors: [], title: '' };
    renderCheck(state);
    const input = {
      title: state.model.title || 'Raster review draft',
      figure: state.model.figureLabel || '',
      page: state.model.page,
      netlist: composed.netlist,
      config: composed.config,
      readings: [],
      questions: [],
      uncertainties: [],
    };
    const request = (typeof api === 'function')
      ? api('studio/resolve', { input, values: {}, recheck: true })
      : Promise.reject(new Error('Local resolve API is not available.'));
    const importRef = state.importRef;
    request.then(result => {
      if (token !== state.check.token || state.importRef !== importRef) return;
      state.check = { status: 'result', message: '', token, result, errors: [], title: '' };
      renderCheck(state);
    }).catch(error => {
      if (token !== state.check.token || state.importRef !== importRef) return;
      state.check = { status: 'error', title: 'Local draft check failed', message: error?.message || 'Could not complete the local check. Your draft edits were kept.', token, result: null, errors: [] };
      renderCheck(state);
    });
  }
  function cancelLocalCheck(state) {
    state.check.token = (state.check.token || 0) + 1;
    state.check = { status: 'cancelled', message: 'Local check cancelled. Draft edits were kept and were not simulated.', token: state.check.token, result: null, errors: [], title: '' };
    renderCheck(state);
  }

  /* ---------- Binding and events ---------- */
  function bindRoot(state, root) {
    const oldDom = state.dom || {};
    if (oldDom.resizeObserver) { try { oldDom.resizeObserver.disconnect(); } catch (_) {} }
    if (oldDom.windowResize && typeof window !== 'undefined') {
      try { window.removeEventListener('resize', oldDom.windowResize); } catch (_) {}
    }
    const dom = {
      root,
      viewport: root.querySelector('[data-raster-viewport]'),
      canvas: root.querySelector('[data-raster-canvas]'),
      image: root.querySelector('[data-raster-image]'),
      fallback: root.querySelector('[data-raster-fallback]'),
      overlay: root.querySelector('[data-raster-overlay]'),
      previewBar: root.querySelector('[data-raster-preview-bar]'),
      tooltip: root.querySelector('[data-raster-tooltip]'),
      zoomLabel: root.querySelector('[data-raster-zoom-label]'),
      details: root.querySelector('[data-raster-details]'),
      componentSelect: root.querySelector('[data-raster-component-select]'),
      issueList: root.querySelector('[data-raster-issues]'),
    };
    state.dom = dom;
    root.classList.toggle('is-fullscreen', state.fullscreen);
    document.body.classList.toggle('raster-fullscreen-open', [...allStates].some(s => s.fullscreen));
    root.querySelectorAll('[data-raster-layer]').forEach(input => {
      input.checked = state.layers[input.getAttribute('data-raster-layer')] !== false;
    });
    const fullscreenBtn = root.querySelector('[data-raster-fullscreen]');
    if (fullscreenBtn) {
      fullscreenBtn.textContent = state.fullscreen ? 'Exit fullscreen' : 'Fullscreen';
      fullscreenBtn.setAttribute('aria-pressed', state.fullscreen ? 'true' : 'false');
    }
    applyLayerVisibility(state);
    applyViewMode(state);
    updateSelectionClasses(state);
    refreshSidePanels(state);
    updatePreviewDom(state);
    syncDirty(state);

    // Preview state: use cache, resume in-flight, or start loading.
    const importedData = state.importRef;
    const page = state.model.page;
    const cached = importedData?.pagePreviews?.[page];
    if (cached) {
      if (state.preview.status !== 'ready' || state.preview.src !== cached) applyPreviewReady(state, cached);
      else updatePreviewDom(state);
    } else if (state.preview.status === 'ready') {
      updatePreviewDom(state);
    } else if (state.preview.status === 'idle') {
      loadPreview(state);
    } else {
      updatePreviewUi(state);
    }

    const schedule = () => scheduleLayout(state);
    if (typeof ResizeObserver === 'function' && dom.viewport) {
      const observer = new ResizeObserver(schedule);
      observer.observe(dom.viewport);
      state.resizeObserver = observer;
    } else if (typeof window !== 'undefined') {
      state.windowResize = schedule;
      window.addEventListener('resize', schedule);
    }
    layoutViewport(state);
    schedule();
    requestAnimationFrame(schedule);

    root.addEventListener('click', event => handleClick(state, event));
    root.addEventListener('change', event => handleChange(state, event));
    root.addEventListener('input', event => handleInput(state, event));
    root.addEventListener('keydown', event => handleKeydown(state, event));
    root.addEventListener('focusin', event => handleFocusIn(state, event));
    root.addEventListener('focusout', event => handleFocusOut(state, event));
    dom.viewport?.addEventListener('pointerdown', event => handlePointerDown(state, event));
    dom.viewport?.addEventListener('pointermove', event => handlePointerMove(state, event));
    dom.viewport?.addEventListener('pointerup', event => handlePointerUp(state, event));
    dom.viewport?.addEventListener('pointercancel', event => handlePointerUp(state, event));
    dom.viewport?.addEventListener('pointerleave', () => { if (!state.drag) hideTooltip(state); });
    dom.viewport?.addEventListener('wheel', event => handleWheel(state, event), { passive: false });
    dom.viewport?.addEventListener('dblclick', event => handleDoubleClick(state, event));
    dom.image?.addEventListener('load', schedule);
    dom.image?.addEventListener('error', () => {
      if (state.preview.status === 'ready') {
        state.preview = { ...state.preview, status: 'error', message: 'The browser could not display the preview image.' };
        updatePreviewUi(state);
      }
    });
  }

  function captureEditFocus(target) {
    return {
      editor: target?.closest?.('[data-raster-editor]')?.getAttribute('data-raster-editor') ?? null,
      field: target?.getAttribute?.('data-raster-edit-field') || null,
      pinIndex: target?.getAttribute?.('data-raster-pin-index') || null,
      checkField: target?.getAttribute?.('data-raster-check-field') || null,
    };
  }
  function restoreEditFocus(state, info) {
    const root = state.dom?.root;
    if (!root || !info) return;
    let target = null;
    if (info.checkField) {
      target = [...root.querySelectorAll('[data-raster-check-field]')].find(el => el.getAttribute('data-raster-check-field') === info.checkField) || null;
    } else if (info.editor != null && info.field) {
      const editor = [...root.querySelectorAll('[data-raster-editor]')].find(el => el.getAttribute('data-raster-editor') === String(info.editor));
      if (editor) {
        if (info.field === 'pin') {
          target = [...editor.querySelectorAll('[data-raster-edit-field="pin"]')].find(el => el.getAttribute('data-raster-pin-index') === String(info.pinIndex)) || null;
        } else {
          target = [...editor.querySelectorAll('[data-raster-edit-field]')].find(el => el.getAttribute('data-raster-edit-field') === info.field) || null;
        }
      }
    }
    if (target && !target.disabled) {
      try { target.focus({ preventScroll: true }); } catch (_) {}
    }
  }
  function commitEditorControl(state, target) {
    const focusInfo = captureEditFocus(target);
    const hadFocus = typeof document !== 'undefined' && document.activeElement === target;
    const editor = target.closest?.('[data-raster-editor]');
    if (editor) {
      const symbolIndex = Number(editor.getAttribute('data-raster-editor'));
      const component = findDraftComponent(state, symbolIndex);
      if (!component) return;
      const field = target.getAttribute('data-raster-edit-field');
      if (field === 'kind') commitComponentField(state, symbolIndex, 'kind', target.value);
      else if (field === 'value') commitComponentField(state, symbolIndex, 'value', target.value);
      else if (field === 'pin') {
        const pinIndex = Number(target.getAttribute('data-raster-pin-index'));
        commitComponentField(state, symbolIndex, 'pin', { index: pinIndex, net: target.value });
      }
      if (hadFocus) restoreEditFocus(state, focusInfo);
      return;
    }
    const checkField = target.getAttribute('data-raster-check-field');
    if (checkField) {
      commitCheckConfigField(state, checkField, target.value);
      if (hadFocus) restoreEditFocus(state, focusInfo);
    }
  }
  function handleClick(state, event) {
    if (state.suppressClick) { state.suppressClick = false; return; }
    const target = event.target;
    if (!target?.closest) return;
    const compareBtn = target.closest('[data-raster-compare-view]');
    if (compareBtn) {
      const mode = compareBtn.getAttribute('data-raster-compare-view');
      if (['original', 'edited', 'differences'].includes(mode)) {
        state.compareView = mode;
        state.viewMode = 'overlay';
        applyViewMode(state);
        refreshOverlay(state);
        refreshComparePanel(state);
      }
      return;
    }
    if (target.closest('[data-raster-add-component]')) { addDraftComponent(state); return; }
    if (target.closest('[data-raster-delete-component]')) {
      if (state.selection?.type === 'component') deleteDraftComponent(state, state.selection.index);
      return;
    }
    if (target.closest('[data-raster-start-persistent]')) { startPersistentDraft(state); return; }
    if (target.closest('[data-raster-retry-failed]')) { retryFailedPersistentAction(state); return; }
    if (target.closest('[data-raster-dismiss-error]')) { dismissPersistentError(state); return; }
    if (target.closest('[data-raster-save-now]')) { savePersistentDraft(state, { kind: 'manual' }); return; }
    if (target.closest('[data-raster-validate]')) { validatePersistentDraft(state); return; }
    if (target.closest('[data-raster-approve]')) {
      const p = state.persistent;
      if (p?.id && p.status === 'ready_for_review' && p.validationFresh && p.canApprove && !state.dirty && !p.busy) {
        p.approvalOpen = true;
        renderPersistentPanel(state);
      }
      return;
    }
    if (target.closest('[data-raster-approve-cancel]')) {
      if (state.persistent) { state.persistent.approvalOpen = false; renderPersistentPanel(state); }
      return;
    }
    if (target.closest('[data-raster-approve-confirm-btn]')) {
      const confirmBox = state.dom?.root?.querySelector('[data-raster-approve-confirm]');
      if (confirmBox?.checked) approvePersistentDraft(state);
      return;
    }
    if (target.closest('[data-raster-conflict-reload]')) { reloadLatestConflict(state); return; }
    if (target.closest('[data-raster-conflict-overwrite]')) { overwriteConflict(state); return; }
    const revertBtn = target.closest('[data-raster-revert]');
    if (revertBtn) { revertPersistentDraft(state, Number(revertBtn.getAttribute('data-raster-revert'))); return; }
    if (target.closest('[data-raster-show-payload]')) {
      if (state.persistent) { state.persistent.payloadOpen = !state.persistent.payloadOpen; renderPersistentPanel(state); }
      return;
    }
    if (target.closest('[data-raster-use-approved]')) { useApprovedPayload(state); return; }
    const viewBtn = target.closest('[data-raster-view]');
    if (viewBtn) {
      const mode = viewBtn.getAttribute('data-raster-view');
      if (mode === 'original' || mode === 'overlay') {
        state.viewMode = mode;
        applyViewMode(state);
      }
      return;
    }
    const zoomBtn = target.closest('[data-raster-zoom]');
    if (zoomBtn) {
      const direction = zoomBtn.getAttribute('data-raster-zoom');
      setZoom(state, state.zoom * (direction === 'in' ? 1.25 : 0.8));
      return;
    }
    if (target.closest('[data-raster-fit]')) { fitView(state); return; }
    if (target.closest('[data-raster-fit-figure]')) { fitFigure(state); return; }
    if (target.closest('[data-raster-fullscreen]')) { toggleFullscreen(state); return; }
    if (target.closest('[data-raster-undo]')) { undoDraft(state); return; }
    if (target.closest('[data-raster-redo]')) { redoDraft(state); return; }
    if (target.closest('[data-raster-reset]')) { resetDraft(state); return; }
    if (target.closest('[data-raster-preview-cancel]')) { cancelPreview(state); return; }
    if (target.closest('[data-raster-preview-retry]')) { state.preview.status = 'idle'; loadPreview(state, { force: true }); return; }
    const issueBtn = target.closest('[data-raster-issue]');
    if (issueBtn) {
      const issue = state.model.issues.find(item => item.index === Number(issueBtn.getAttribute('data-raster-issue')));
      if (issue && issue.symbolIndex != null) selectSymbol(state, issue.symbolIndex);
      return;
    }
    if (target.closest('[data-raster-check]')) { runLocalCheck(state); return; }
    if (target.closest('[data-raster-check-cancel]')) { cancelLocalCheck(state); return; }
    if (target.closest('[data-raster-check-dismiss]')) { state.check = { status: 'idle', message: '', token: (state.check.token || 0) + 1, result: null, errors: [], title: '' }; renderCheck(state); return; }
    const editBtn = target.closest('[data-raster-edit-component]');
    if (editBtn) {
      const symbolIndex = Number(editBtn.getAttribute('data-raster-edit-component'));
      const component = findDraftComponent(state, symbolIndex);
      if (component) selectSymbol(state, symbolIndex, { focusDetails: true });
      return;
    }
    const symbolEl = target.closest('[data-symbol-index]');
    if (symbolEl) { selectSymbol(state, Number(symbolEl.getAttribute('data-symbol-index'))); return; }
    const wireEl = target.closest('[data-wire-index]');
    if (wireEl) { selectWire(state, Number(wireEl.getAttribute('data-wire-index'))); return; }
    const junctionEl = target.closest('[data-junction-index]');
    if (junctionEl) { selectJunction(state, Number(junctionEl.getAttribute('data-junction-index'))); return; }
    hideTooltip(state);
  }
  function handleChange(state, event) {
    const target = event.target;
    if (!target) return;
    if (target.matches?.('[data-raster-preview-file]')) {
      attachPreviewFile(state, target.files?.[0]);
      return;
    }
    if (target.matches?.('[data-raster-layer]')) {
      const key = target.getAttribute('data-raster-layer');
      if (key in state.layers) {
        state.layers[key] = !!target.checked;
        applyLayerVisibility(state);
      }
      return;
    }
    if (target.matches?.('[data-raster-component-select]')) {
      const value = target.value;
      if (value !== '') selectSymbol(state, Number(value));
      return;
    }
    if (target.matches?.('[data-raster-approve-confirm]')) {
      const btn = state.dom?.root?.querySelector('[data-raster-approve-confirm-btn]');
      if (btn) btn.disabled = !target.checked;
      return;
    }
    const compConfirm = target.closest?.('[data-raster-confirm]');
    if (compConfirm) {
      const editor = compConfirm.closest('[data-raster-editor]');
      if (editor) {
        const symbolIndex = Number(editor.getAttribute('data-raster-editor'));
        const flag = compConfirm.getAttribute('data-raster-confirm');
        commitComponentConfirmation(state, symbolIndex, flag, target.checked);
        const next = state.dom?.root?.querySelector(`[data-raster-editor="${symbolIndex}"] [data-raster-confirm="${flag}"]`);
        if (next) { try { next.focus({ preventScroll: true }); } catch (_) {} }
      }
      return;
    }
    const figConfirm = target.closest?.('[data-raster-figure-confirm]');
    if (figConfirm) {
      const flag = figConfirm.getAttribute('data-raster-figure-confirm');
      commitFigureConfirmation(state, flag, target.checked);
      const next = state.dom?.root?.querySelector(`[data-raster-figure-confirm="${flag}"]`);
      if (next) { try { next.focus({ preventScroll: true }); } catch (_) {} }
      return;
    }
    if (target.matches?.('[data-raster-check-field]')) {
      commitEditorControl(state, target);
      return;
    }
    const componentSelect = target.closest?.('[data-raster-component-select]');
    if (componentSelect) return;
    const editor = target.closest?.('[data-raster-editor]');
    if (editor) commitEditorControl(state, target);
  }
  function handleInput(state, event) {
    const target = event.target;
    if (!target) return;
    if (target.matches?.('[data-raster-layer]')) {
      const key = target.getAttribute('data-raster-layer');
      if (key in state.layers) {
        state.layers[key] = !!target.checked;
        applyLayerVisibility(state);
      }
    }
  }
  function handleKeydown(state, event) {
    const target = event.target;
    const key = event.key;
    if (key === 'Enter' && target?.matches?.('[data-raster-edit-field="value"],[data-raster-edit-field="pin"],[data-raster-check-field="frequency"],[data-raster-check-field="amplitude"]')) {
      event.preventDefault();
      commitEditorControl(state, target);
      return;
    }
    const editor = target?.closest?.('[data-raster-editor],[data-raster-check-field],[data-raster-check-config]');
    if ((event.ctrlKey || event.metaKey) && !editor && !target?.matches?.('input,textarea,select')) {
      const lower = key.toLowerCase();
      if (lower === 'z' && !event.shiftKey) { event.preventDefault(); undoDraft(state); return; }
      if ((lower === 'z' && event.shiftKey) || lower === 'y') { event.preventDefault(); redoDraft(state); return; }
    }
    if (target?.closest?.('[data-raster-viewport]')) {
      if (key === '+' || key === '=') { event.preventDefault(); setZoom(state, state.zoom * 1.25); return; }
      if (key === '-' || key === '_') { event.preventDefault(); setZoom(state, state.zoom * 0.8); return; }
      if (key === '0') { event.preventDefault(); fitView(state); return; }
      if (key === 'ArrowLeft') { event.preventDefault(); panBy(state, 36, 0); return; }
      if (key === 'ArrowRight') { event.preventDefault(); panBy(state, -36, 0); return; }
      if (key === 'ArrowUp') { event.preventDefault(); panBy(state, 0, 36); return; }
      if (key === 'ArrowDown') { event.preventDefault(); panBy(state, 0, -36); return; }
    }
    if (key === 'Enter' || key === ' ') {
      const symbolEl = target?.closest?.('[data-symbol-index]');
      if (symbolEl) {
        event.preventDefault();
        selectSymbol(state, Number(symbolEl.getAttribute('data-symbol-index')));
      }
    }
    handleReviewShortcut(state.importRef, state, event);
    if (key === 'Escape' && state.fullscreen) {
      event.preventDefault();
      toggleFullscreen(state, false);
    }
  }
  function handleFocusIn(state, event) {
    const target = event.target;
    if (!target?.closest) return;
    if (target.closest('[data-symbol-index]')) {
      const rect = target.getBoundingClientRect();
      showTooltip(state, rect.left + rect.width / 2, rect.top + rect.height / 2, target);
    }
  }
  function handleFocusOut(state, event) {
    if (!event.relatedTarget || !state.dom?.root?.contains(event.relatedTarget)) hideTooltip(state);
  }
  function pointerDistance(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
  }
  function handlePointerDown(state, event) {
    if (event.button != null && event.button !== 0 && event.pointerType === 'mouse') return;
    if (event.target?.closest?.('button,input,select,textarea,a')) return;
    const viewport = state.dom?.viewport;
    if (!viewport) return;
    state.pointers = state.pointers || new Map();
    state.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    try { viewport.setPointerCapture?.(event.pointerId); } catch (_) {}
    if (state.pointers.size === 1) {
      state.drag = {
        mode: state.zoom > 1.001 ? 'pan' : 'pending',
        startX: event.clientX, startY: event.clientY,
        startTx: state.tx, startTy: state.ty, moved: false, pointerId: event.pointerId,
      };
    } else if (state.pointers.size === 2) {
      const [a, b] = [...state.pointers.values()];
      state.drag = {
        mode: 'pinch', startDistance: Math.max(1, pointerDistance(a, b)),
        startZoom: state.zoom, startMidX: (a.x + b.x) / 2, startMidY: (a.y + b.y) / 2,
        startTx: state.tx, startTy: state.ty, moved: true,
      };
    }
  }
  function handlePointerMove(state, event) {
    if (state.pointers?.has(event.pointerId)) state.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const drag = state.drag;
    if (!drag) {
      if (event.target && event.pointerType === 'mouse') showTooltip(state, event.clientX, event.clientY, event.target);
      return;
    }
    hideTooltip(state);
    if (drag.mode === 'pinch' && state.pointers?.size >= 2) {
      event.preventDefault();
      const viewport = state.dom?.viewport;
      if (!viewport) return;
      const [a, b] = [...state.pointers.values()];
      const dist = Math.max(1, pointerDistance(a, b));
      const rect = viewport.getBoundingClientRect();
      const midX = (a.x + b.x) / 2 - rect.left, midY = (a.y + b.y) / 2 - rect.top;
      const nextZoom = Math.max(0.75, Math.min(6, drag.startZoom * dist / drag.startDistance));
      state.autoFit = null;
      const startPointX = (drag.startMidX - rect.left - drag.startTx) / drag.startZoom;
      const startPointY = (drag.startMidY - rect.top - drag.startTy) / drag.startZoom;
      state.zoom = nextZoom;
      state.tx = midX - startPointX * nextZoom;
      state.ty = midY - startPointY * nextZoom;
      clampPan(state);
      applyTransform(state);
      return;
    }
    if (drag.mode === 'pending' || drag.mode === 'pan') {
      const dx = event.clientX - drag.startX, dy = event.clientY - drag.startY;
      if (!drag.moved && Math.hypot(dx, dy) > 3) {
        drag.moved = true;
        if (state.zoom > 1.001) drag.mode = 'pan';
        else drag.mode = 'pan';
      }
      if (drag.moved && state.zoom > 1.001) {
        event.preventDefault();
        state.autoFit = null;
        state.dom?.viewport?.classList.add('is-panning');
        state.tx = drag.startTx + dx;
        state.ty = drag.startTy + dy;
        clampPan(state);
        applyTransform(state);
      }
    }
  }
  function handlePointerUp(state, event) {
    state.pointers?.delete(event.pointerId);
    const drag = state.drag;
    state.dom?.viewport?.classList.remove('is-panning');
    if (drag?.moved) {
      state.suppressClick = true;
      setTimeout(() => { state.suppressClick = false; }, 0);
    }
    if (!state.pointers || state.pointers.size === 0) {
      state.pointers = new Map();
      state.drag = null;
    } else if (state.pointers.size === 1) {
      const [remaining] = [...state.pointers.values()];
      state.drag = {
        mode: state.zoom > 1.001 ? 'pan' : 'pending',
        startX: remaining.x, startY: remaining.y,
        startTx: state.tx, startTy: state.ty, moved: false, pointerId: event.pointerId,
      };
    } else {
      state.drag = null;
    }
  }
  function handleWheel(state, event) {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    const viewport = state.dom?.viewport;
    if (!viewport) return;
    const rect = viewport.getBoundingClientRect();
    const factor = event.deltaY < 0 ? 1.15 : 1 / 1.15;
    setZoom(state, state.zoom * factor, event.clientX - rect.left, event.clientY - rect.top);
  }
  function handleDoubleClick(state, event) {
    if (event.target?.closest?.('button,input,select,textarea')) return;
    const viewport = state.dom?.viewport;
    if (!viewport) return;
    const rect = viewport.getBoundingClientRect();
    if (state.zoom > 1.5) fitView(state);
    else setZoom(state, 2, event.clientX - rect.left, event.clientY - rect.top);
  }

  /* ---------- Persistent server drafts, validation, approval and conflicts ---------- */
  function formatTime(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  }
  function serverGraphSignature(graph) {
    if (!graph || typeof graph !== 'object') return '';
    const components = (Array.isArray(graph.components) ? graph.components : []).map(comp => ({
      original_id: comp.original_id ? String(comp.original_id).toUpperCase() : null,
      added: !!comp.added,
      id: String(comp.id || '').toUpperCase(),
      kind: String(comp.kind || '').toUpperCase(),
      value: String(comp.value ?? '?').trim() || '?',
      pins: (Array.isArray(comp.pins) ? comp.pins : []).map(pin => {
        let net = String(pin.net ?? '').trim().toLowerCase();
        if (net === 'gnd' || net === 'ground') net = '0';
        return net;
      }),
      confirmations: {
        orientation: !!(comp.confirmations || {}).orientation,
        pin_order: !!(comp.confirmations || {}).pin_order,
        polarity: !!(comp.confirmations || {}).polarity,
      },
      synthetic_box: Array.isArray(comp.synthetic_box) ? comp.synthetic_box.slice(0, 4) : null,
    }));
    components.sort((a, b) => `${a.original_id || ''}|${a.id}`.localeCompare(`${b.original_id || ''}|${b.id}`));
    const cfg = graph.checkConfig || graph.config || {};
    const conf = graph.confirmations || {};
    return JSON.stringify({
      components,
      checkConfig: {
        source: String(cfg.source ?? '').toUpperCase(),
        output: String(cfg.output ?? '').toLowerCase(),
        frequency: String(cfg.frequency ?? '1000').trim(),
        amplitude: String(cfg.amplitude ?? '1').trim(),
        waveform: String(cfg.waveform || 'sine').toLowerCase(),
      },
      confirmations: { ground: !!conf.ground, junction: !!conf.junction, reviewed: !!conf.reviewed },
      notes: String(graph.notes || ''),
    });
  }
  function draftSignature(draft) {
    return serverGraphSignature(serializeDraftForServer(draft));
  }
  function persistentFromDetail(detail, previous = null) {
    return {
      id: detail.id,
      revision: detail.revision,
      status: detail.status,
      statusLabel: detail.status_label || statusLabel(detail.status),
      validatedRevision: detail.validated_revision ?? null,
      validation: detail.validation && typeof detail.validation === 'object' ? detail.validation : {},
      validationFresh: !!detail.validation_fresh,
      canApprove: !!detail.can_approve,
      approvedBy: detail.approved_by || null,
      approvedAt: detail.approved_at || null,
      approvedRevision: detail.approved_revision ?? null,
      reviewPayload: detail.review_payload || {},
      revisions: Array.isArray(detail.revisions) ? detail.revisions : [],
      revisionCount: detail.revision_count || (Array.isArray(detail.revisions) ? detail.revisions.length : 1),
      saveState: 'saved',
      error: '',
      errorAction: '',
      revertTarget: null,
      conflict: null,
      busy: false,
      validating: false,
      approving: false,
      reverting: false,
      approvalOpen: false,
      payloadOpen: false,
      savedAt: Date.now(),
      autosaveTimer: null,
      token: previous?.token || 0,
    };
  }
  function statusLabel(key) {
    return STATUS_LABELS[key] || 'Incomplete';
  }
  function statusPillClass(key) {
    return STATUS_PILL[key] || '';
  }
  function clearAutosave(state) {
    if (state?.persistent?.autosaveTimer) {
      clearTimeout(state.persistent.autosaveTimer);
      state.persistent.autosaveTimer = null;
    }
  }
  function scheduleAutosave(state) {
    const p = state?.persistent;
    if (!p?.id || !state.dirty || p.busy || p.validating || p.approving || p.reverting || p.conflict) return;
    if (p.autosaveTimer) clearTimeout(p.autosaveTimer);
    p.autosaveTimer = setTimeout(() => {
      if (!state.persistent || state.persistent !== p) return;
      p.autosaveTimer = null;
      if (state.dirty && state.persistent?.id && !state.persistent.conflict && !state.persistent.busy) {
        savePersistentDraft(state, { kind: 'auto', quiet: true });
      }
    }, 1000);
  }
  function persistentPanelHtml(state) {
    const p = state.persistent;
    const status = currentFigureStatus(state);
    const server = !!(p && p.id);
    const dirty = state.dirty;
    const conflict = !!p?.conflict;
    const saveText = !server
      ? p?.saveState === 'saving'
        ? 'Saving…'
        : p?.saveState === 'error'
          ? 'Save failed — retry'
          : 'Local draft only — not saved to server'
      : p.saveState === 'saving'
        ? 'Saving…'
        : p.validating
          ? 'Validating…'
          : p.approving
            ? 'Approving…'
            : p.reverting
              ? 'Reverting…'
              : p.saveState === 'error'
                ? 'Request failed — retry'
                : p.saveState === 'conflict'
                  ? 'Conflict — server revision changed'
                  : dirty
                    ? 'Unsaved local changes'
                    : `Saved · revision ${p.revision}`;
    let html = `<div class="spread"><h3>Persistent review draft</h3><span class="pill ${statusPillClass(status)}" data-raster-server-status>${escR(statusLabel(status))}</span></div>
      <p class="sm">${server ? `Server draft #${p.id} · revision ${p.revision}${state.importRef?.name ? ' · ' + escR(state.importRef.name) : ''}` : 'Save this figure to the server to enable autosave, backend validation, explicit approval and revision history.'}</p>
      <div class="row raster-save-row"><span class="raster-save-indicator raster-save-${escR(p?.saveState || 'local')}" data-raster-save-indicator role="status" aria-live="polite">${escR(saveText)}</span>${dirty ? '<span class="raster-badge is-dirty">Local changes</span>' : ''}</div>
      <div class="row raster-persistent-actions">`;
    if (!server) {
      html += `<button type="button" class="small" data-raster-start-persistent data-persist-focus="start" ${p?.busy || p?.saveState === 'saving' ? 'disabled' : ''}>${p?.busy || p?.saveState === 'saving' ? 'Saving…' : 'Save to server'}</button>`;
    } else {
      const busy = p.busy || p.saveState === 'saving';
      const blocked = conflict;
      html += `<button type="button" class="small" data-raster-save-now data-persist-focus="save" ${busy || blocked ? 'disabled' : ''}>${busy ? 'Saving…' : 'Save now'}</button>`;
      html += `<button type="button" class="alt small" data-raster-validate data-persist-focus="validate" ${busy || blocked || p.validating ? 'disabled' : ''}>${p.validating ? 'Validating…' : 'Validate draft'}</button>`;
      const canApproveNow = !blocked && p.status === 'ready_for_review' && p.validationFresh && p.canApprove && !dirty && !busy && !p.validating && !p.approving;
      const approveTitle = blocked
        ? 'Resolve the save conflict before validation or approval'
        : canApproveNow
          ? 'Open explicit instructor approval confirmation'
          : dirty
            ? 'Save and validate local changes first'
            : p.status !== 'ready_for_review'
              ? 'Backend validation must pass and status must be Ready for review'
              : 'Run backend validation for the current revision first';
      html += `<button type="button" class="small" data-raster-approve data-persist-focus="approve" ${canApproveNow ? '' : 'disabled'} title="${escR(approveTitle)}">${p.approving ? 'Approving…' : 'Approve…'}</button>`;
    }
    html += '</div>';
    if (!server) {
      html += '<p class="sm">Local-only drafts still support browser undo/redo and the local SPICE check. Saving to the server requires selecting the same PDF again so its SHA-256 fingerprint can be computed.</p>';
      if (p?.error) {
        html += `<div class="note warn raster-persist-error" role="alert"><b>Save failed</b><p>${escR(p.error)}</p><p class="sm">Your local edits are still in this browser tab and were not lost.</p><div class="row"><button type="button" class="alt small" data-raster-retry-failed data-persist-focus="retry-save">Retry save</button><button type="button" class="text small" data-raster-dismiss-error data-persist-focus="dismiss-error">Dismiss</button></div></div>`;
      }
    } else {
      if (p.conflict) {
        html += `<div class="note warn raster-conflict" role="alert"><b>Save conflict detected</b><p>${escR(p.conflict.message || 'The server draft changed in another tab or session. Your local edits were kept and were not overwritten.')}</p><p class="sm">Server revision: ${escR(p.conflict.currentRevision ?? 'unknown')}${p.conflict.currentStatus ? ' · ' + escR(statusLabel(p.conflict.currentStatus)) : ''}</p><div class="row"><button type="button" class="alt small" data-raster-conflict-reload data-persist-focus="conflict-reload">Load latest revision</button><button type="button" class="small" data-raster-conflict-overwrite data-persist-focus="conflict-overwrite">Overwrite with my edits…</button></div></div>`;
      }
      if (p.error && p.saveState === 'error') {
        const errAction = p.errorAction || 'save';
        const errTitle = { save: 'Save failed', validate: 'Backend validation request failed', approve: 'Approval request failed', revert: 'Revert request failed' }[errAction] || 'Request failed';
        const retryLabel = { save: 'Retry save', validate: 'Retry validation', approve: 'Review and retry approval', revert: 'Retry revert' }[errAction] || 'Retry';
        const canRetry = errAction !== 'approve' || (p.status === 'ready_for_review' && p.validationFresh && p.canApprove && !dirty && !conflict);
        html += `<div class="note warn raster-persist-error" role="alert"><b>${escR(errTitle)}</b><p>${escR(p.error)}</p><p class="sm">Your local edits are still in this browser tab and were not lost.</p><div class="row">${canRetry ? `<button type="button" class="alt small" data-raster-retry-failed data-persist-focus="retry-failed">${escR(retryLabel)}</button>` : ''}<button type="button" class="text small" data-raster-dismiss-error data-persist-focus="dismiss-error">Dismiss</button></div></div>`;
      }
      if (p.status === 'instructor_approved' && dirty) {
        html += `<div class="note warn sm">This draft was approved at revision ${escR(p.approvedRevision ?? p.revision)}. Saving local changes reopens it for validation and clears approval.</div>`;
      }
      if (p.approvalOpen) {
        html += `<div class="note warn raster-approval-box" role="group" aria-label="Approval confirmation"><b>Confirm instructor approval</b><p>I reviewed the corrected graph against the handout, confirmed pin and polarity choices, and understand that a successful simulation alone does not prove electrical correctness.</p><label class="row raster-confirm"><input type="checkbox" data-raster-approve-confirm> I explicitly approve revision ${escR(p.revision)} of this corrected draft.</label><div class="row"><button type="button" class="small" data-raster-approve-confirm-btn data-persist-focus="approve-confirm" disabled>Confirm approval</button><button type="button" class="alt small" data-raster-approve-cancel data-persist-focus="approve-cancel">Cancel</button></div></div>`;
      }
      const validation = p.validation && typeof p.validation === 'object' ? p.validation : null;
      if (validation && Object.keys(validation).length) {
        if (!p.validationFresh) {
          html += `<div class="note raster-validation-stale" data-raster-validation-result>Last backend validation was for revision ${escR(p.validatedRevision ?? '?')}; current draft revision is ${escR(p.revision)}. Validate again.</div>`;
        } else if (validation.ok) {
          const sim = validation.simulation_summary || {};
          const checks = validation.checks || {};
          html += `<div class="note raster-server-ok" data-raster-validation-result><b>Backend validation passed · revision ${escR(p.revision)}</b><p>Status: Ready for review. ${escR(validation.disclaimer || 'Simulation success does not verify electrical correctness; explicit instructor approval is still required.')}</p>${Object.keys(checks).length ? `<p class="sm">${escR(checks.components ?? 0)} components · ${escR(checks.pins_assigned ?? 0)}/${escR(checks.pins_expected ?? 0)} pins assigned · confirmations complete: ${checks.confirmations_complete ? 'yes' : 'no'}</p>` : ''}${Object.keys(sim).length ? `<div class="raster-mini-metrics">${['dc', 'vpp', 'gain', 'phase'].filter(key => sim[key] != null).map(key => `<span><small>${escR(key.toUpperCase())}</small> <b>${Number.isFinite(Number(sim[key])) ? Number(Number(sim[key]).toPrecision(5)) : '—'}</b></span>`).join('')}</div>` : ''}</div>`;
        } else {
          const errors = Array.isArray(validation.errors) ? validation.errors : [];
          html += `<div class="note warn" data-raster-validation-result role="alert"><b>Backend validation found ${errors.length} issue${errors.length === 1 ? '' : 's'} · revision ${escR(p.revision)}</b><ul class="raster-validation-errors">${errors.map(err => `<li><code>${escR(err.code || 'error')}</code> ${escR(err.message || '')}</li>`).join('')}</ul><p class="sm">${escR(validation.disclaimer || '')}</p></div>`;
        }
      } else if (p.status !== 'incomplete') {
        html += '<p class="sm">No fresh backend validation is available yet. Use Validate draft.</p>';
      }
      if (p.status === 'instructor_approved' && p.reviewPayload && p.reviewPayload.status) {
        const rp = p.reviewPayload;
        html += `<div class="note raster-approved" data-raster-approved><b>Instructor approved · revision ${escR(rp.revision ?? p.revision)}</b><p>Approved by ${escR(p.approvedBy || rp.approval?.approved_by || 'instructor')}${p.approvedAt || rp.approval?.approved_at ? ' at ' + escR(formatTime(p.approvedAt || rp.approval?.approved_at)) : ''}. Approval did not publish or create a lab automatically.</p><div class="row"><button type="button" class="alt small" data-raster-use-approved data-persist-focus="use-approved">Create lab draft from approved payload…</button><button type="button" class="text small" data-raster-show-payload data-persist-focus="show-payload">${p.payloadOpen ? 'Hide payload' : 'View review payload'}</button></div>${p.payloadOpen ? `<pre class="raster-payload-preview">${escR(JSON.stringify({ schema: rp.schema, draft_id: rp.draft_id, revision: rp.revision, netlist: rp.netlist, config: rp.config, approval: rp.approval }, null, 2))}</pre>` : ''}</div>`;
      }
      const revisions = Array.isArray(p.revisions) ? p.revisions : [];
      if (revisions.length) {
        html += `<details class="raster-revisions"><summary>Revision history (${escR(revisions.length)})</summary><ol class="raster-revision-list">${revisions.map(rev => `<li class="${rev.number === p.revision ? 'is-current' : ''}"><div class="spread"><span><b>r${escR(rev.number)}</b> · ${escR(rev.kind)} · ${escR(statusLabel(rev.status))}${rev.approved ? ' · approved' : ''}${rev.created ? ' · ' + escR(formatTime(rev.created)) : ''}</span>${rev.number !== p.revision ? `<button type="button" class="text small" data-raster-revert="${escR(rev.number)}" data-persist-focus="revert-${escR(rev.number)}" ${p.busy || p.reverting || conflict ? 'disabled' : ''}>Revert</button>` : '<span class="raster-badge">Current</span>'}</div>${rev.note ? `<small>${escR(rev.note)}</small>` : ''}</li>`).join('')}</ol></details>`;
      }
    }
    return html;
  }
  function updateSavedDraftHeader(state) {
    const saved = state.importRef?.savedRasterDraft;
    const p = state.persistent;
    if (!saved || !p?.id) return;
    saved.id = p.id;
    saved.revision = p.revision;
    saved.status = p.status;
    saved.status_label = statusLabel(p.status);
    const el = typeof document !== 'undefined' ? document.getElementById('batchCount') : null;
    if (el) el.textContent = `Saved raster review draft #${p.id} · ${saved.title || ''} · ${statusLabel(p.status)} · revision ${p.revision}`;
  }
  function renderPersistentPanel(state) {
    const root = state.dom?.root;
    const host = root?.querySelector('[data-raster-persistent]');
    if (!host) return;
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    const focusKey = active && host.contains(active) ? active.getAttribute('data-persist-focus') : null;
    host.innerHTML = persistentPanelHtml(state);
    const status = currentFigureStatus(state);
    root.dataset.rasterReviewStatus = status;
    root.dataset.rasterSaveState = state.persistent?.id ? (state.persistent.saveState || 'saved') : (state.dirty ? 'local-dirty' : 'local');
    updateSavedDraftHeader(state);
    const headerStatus = root.querySelector('[data-raster-header-status]');
    if (headerStatus) {
      headerStatus.textContent = statusLabel(status);
      headerStatus.className = `pill ${statusPillClass(status)}`;
    }
    const summaryStatus = root.querySelector('[data-raster-summary-status]');
    if (summaryStatus) summaryStatus.textContent = statusLabel(status);
    const simBadge = root.querySelector('[data-raster-simulation-badge]');
    if (simBadge) simBadge.textContent = status === 'ready_for_review' || status === 'instructor_approved' ? 'Backend validated' : 'Not simulated';
    if (focusKey) {
      const target = [...host.querySelectorAll('[data-persist-focus]')].find(el => el.getAttribute('data-persist-focus') === focusKey);
      if (target && !target.disabled) { try { target.focus({ preventScroll: true }); } catch (_) {} }
    }
  }
  function diffPanelHtml(state) {
    const diff = localDiff(state);
    const validation = state.persistent?.validationFresh ? state.persistent.validation : null;
    const serverErrors = validation && !validation.ok && Array.isArray(validation.errors) ? validation.errors : [];
    const section = (title, rows, cls) => rows.length
      ? `<div class="raster-diff-group ${cls}"><b>${escR(title)} (${rows.length})</b><ul>${rows.map(row => `<li>${row}</li>`).join('')}</ul></div>`
      : '';
    const addedRows = diff.added_components.map(item => `<span class="raster-diff-sign plus" aria-hidden="true">+</span> <b>Added</b> ${escR(item.id)} · ${escR(kindInfo(item.kind).label)} · value ${escR(item.value || '?')}`);
    const deletedRows = diff.deleted_components.map(item => `<span class="raster-diff-sign minus" aria-hidden="true">×</span> <b>Deleted</b> ${escR(item.id)} · ${escR(kindInfo(item.kind).label)}`);
    const valueRows = diff.changed_values.map(item => `<span class="raster-diff-sign tilde" aria-hidden="true">~</span> <b>Changed value</b> ${escR(item.component)}: ${escR(item.from)} → ${escR(item.to)}`);
    const connRows = diff.changed_connections.map(item => `<span class="raster-diff-sign neq" aria-hidden="true">≠</span> <b>Changed pin</b> ${escR(item.component)} ${escR(item.pin)}: ${escR(item.from || 'unassigned')} → ${escR(item.to || 'unassigned')}`);
    const typeRows = diff.changed_types.map(item => `<span class="raster-diff-sign tilde" aria-hidden="true">~</span> <b>Changed type/ID</b> ${escR(item.from)} → ${escR(item.to)}`);
    const resolvedRows = diff.resolved_uncertainties.map(item => `<span class="raster-diff-sign ok" aria-hidden="true">✓</span> <b>Resolved</b> ${item.component ? escR(item.component) + ': ' : ''}${escR(item.message)} — ${escR(item.resolution || '')}`);
    const remainingRows = diff.remaining_issues.map(item => `<span class="raster-diff-sign warn" aria-hidden="true">!</span> <b>Remaining</b> ${item.component ? escR(item.component) + ': ' : ''}${escR(item.message)} — ${escR(item.resolution || '')}`);
    const serverRows = serverErrors.map(err => `<span class="raster-diff-sign warn" aria-hidden="true">!</span> <b>Backend validation</b> <code>${escR(err.code || 'error')}</code> ${escR(err.message || '')}`);
    const all = addedRows.length + deletedRows.length + valueRows.length + connRows.length + typeRows.length + resolvedRows.length + remainingRows.length + serverRows.length;
    return `<div class="spread"><h3>Differences · Original vs Edited</h3><span class="raster-badge">${diff.counts.added + diff.counts.deleted + diff.counts.changed_values + diff.counts.changed_connections + diff.counts.changed_types} changes</span></div>
      <p class="sm">Signs and words are shown alongside colour for added (+), deleted (×), changed (~), connection (≠), resolved (✓) and remaining (!) items.</p>
      ${section('Added components', addedRows, 'is-added')}
      ${section('Deleted components', deletedRows, 'is-deleted')}
      ${section('Changed values', valueRows, 'is-changed')}
      ${section('Changed pin connections', connRows, 'is-changed')}
      ${section('Changed type / ID', typeRows, 'is-changed')}
      ${section('Resolved uncertainties', resolvedRows, 'is-resolved')}
      ${section('Remaining problems', remainingRows.concat(serverRows), 'is-remaining')}
      ${all === 0 ? '<p class="sm">No differences from the detected graph and no remaining uncertainty cues.</p>' : ''}`;
  }
  function refreshComparePanel(state) {
    const root = state.dom?.root;
    if (!root) return;
    root.querySelectorAll('[data-raster-compare-view]').forEach(btn => {
      const active = btn.getAttribute('data-raster-compare-view') === state.compareView;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    const panel = root.querySelector('[data-raster-diff-panel]');
    if (panel) {
      panel.hidden = state.compareView !== 'differences';
      panel.innerHTML = state.compareView === 'differences' ? diffPanelHtml(state) : '';
    }
    const note = root.querySelector('[data-raster-compare-note]');
    if (note) {
      note.textContent = state.compareView === 'original'
        ? 'Showing the original detected graph (read-only). Local edits are preserved in the Edited view.'
        : state.compareView === 'differences'
          ? 'Showing differences: added (+), changed (~), deleted (DEL) and remaining issues.'
          : 'Showing the current edited graph from the local draft.';
    }
  }
  function applyServerDetailToState(state, detail, options = {}) {
    if (!state || !detail) return;
    if (options.loadGraph !== false) {
      state.draft = draftFromEditedGraph(state, detail.edited_graph || {});
      state.history = [];
      state.redo = [];
      if (state.selection?.type === 'component' && !modelSymbolFor(state, state.selection.index)) state.selection = null;
      state.check = { status: 'idle', message: '', token: (state.check.token || 0) + 1, result: null, errors: [], title: '' };
    }
    state.persistent = persistentFromDetail(detail, state.persistent);
    state.serverBaselineSig = draftSignature(state.draft);
    syncDirty(state);
    if (state.dom?.root) {
      refreshOverlay(state);
      refreshSidePanels(state);
      refreshComparePanel(state);
      updateManagerForImport(state.importRef);
    }
  }
  async function handlePersistentError(state, error, action = 'save') {
    const p = state.persistent;
    if (!p) return;
    const status = error?.status;
    const message = error?.message || 'Request failed.';
    p.errorAction = action;
    p.busy = false;
    p.validating = false;
    p.approving = false;
    p.reverting = false;
    if (status === 409 && /changed since|conflict/i.test(message)) {
      p.saveState = 'conflict';
      p.error = '';
      p.conflict = { message, currentRevision: null, currentStatus: null, current: null };
      try {
        const res = await api(`raster/drafts/${p.id}`);
        const detail = res?.draft;
        if (detail && state.persistent === p) {
          p.conflict.currentRevision = detail.revision;
          p.conflict.currentStatus = detail.status;
          p.conflict.current = detail;
        }
      } catch (_) {}
    } else if (status === 409) {
      p.saveState = 'error';
      p.error = message;
      try {
        const res = await api(`raster/drafts/${p.id}`);
        const detail = res?.draft;
        if (detail && state.persistent === p) {
          const merged = persistentFromDetail(detail, p);
          merged.saveState = 'error';
          merged.error = message;
          merged.errorAction = action;
          merged.revertTarget = p.revertTarget;
          merged.conflict = p.conflict || null;
          state.persistent = merged;
        }
      } catch (_) {}
    } else {
      p.saveState = 'error';
      p.error = message;
    }
    renderPersistentPanel(state);
    refreshComparePanel(state);
    updateManagerForImport(state.importRef);
  }
  async function ensureSourceFingerprint(state) {
    const imp = state.importRef;
    if (imp?.rasterSourceFingerprint) return imp.rasterSourceFingerprint;
    const file = typeof importSource !== 'undefined' ? importSource : null;
    if (!file) throw Error('Select the same PDF document again to compute its fingerprint and save a server draft.');
    let hex = '';
    try {
      const subtle = globalThis.crypto && globalThis.crypto.subtle;
      if (subtle && typeof file.arrayBuffer === 'function') {
        const buffer = await file.arrayBuffer();
        const digest = await subtle.digest('SHA-256', buffer);
        hex = Array.from(new Uint8Array(digest)).map(byte => byte.toString(16).padStart(2, '0')).join('');
      }
    } catch (_) {}
    if (!/^[0-9a-f]{64}$/.test(hex) && typeof api === 'function' && typeof formData === 'function') {
      const response = await api('raster/fingerprint', formData(file, {}));
      hex = String(response?.fingerprint || '').toLowerCase();
    }
    if (!/^[0-9a-f]{64}$/.test(hex)) throw Error('Could not compute the source PDF fingerprint.');
    if (imp) imp.rasterSourceFingerprint = hex;
    return hex;
  }
  async function startPersistentDraft(state) {
    if (state.persistent?.busy) return false;
    const imp = state.importRef;
    const token = (state.persistent?.token || 0) + 1;
    state.persistent = { ...(state.persistent || {}), id: null, busy: true, saveState: 'saving', error: '', conflict: null, token };
    renderPersistentPanel(state);
    updateManagerForImport(state.importRef);
    try {
      const fingerprint = await ensureSourceFingerprint(state);
      if (token !== state.persistent?.token) return false;
      const localServerGraph = serializeDraftForServer(state.draft);
      const localSig = serverGraphSignature(localServerGraph);
      const payload = {
        figure: state.figure,
        source_fingerprint: fingerprint,
        source_name: (typeof importSource !== 'undefined' && importSource?.name) || imp?.name || 'handout.pdf',
        page: state.model.page || Number(state.figure?.page) || 1,
        figure_identity: state.figure?.figure || '',
        title: state.model.title || state.figure?.title || 'Raster figure',
        edited_graph: localServerGraph,
      };
      const response = await api('raster/drafts', payload);
      if (token !== state.persistent?.token || state.importRef !== imp) return false;
      const detail = response?.draft;
      if (!detail) throw Error('Server did not return a draft.');
      const serverSig = serverGraphSignature(detail.edited_graph || {});
      state.persistent = persistentFromDetail(detail, state.persistent);
      if (response.created || localSig === serverSig) {
        if (!response.created) {
          applyServerDetailToState(state, detail, { loadGraph: true });
        } else {
          state.serverBaselineSig = serverSig;
          syncDirty(state);
          refreshOverlay(state);
          refreshSidePanels(state);
          refreshComparePanel(state);
          updateManagerForImport(state.importRef);
        }
        if (typeof toast === 'function') toast(response.created ? 'Draft saved to server · revision 1.' : 'Opened existing server draft.');
        return true;
      }
      state.persistent.status = detail.status;
      state.persistent.validatedRevision = detail.validated_revision ?? null;
      state.persistent.validation = detail.validation || {};
      state.persistent.validationFresh = !!detail.validation_fresh;
      state.persistent.canApprove = !!detail.can_approve;
      state.persistent.revisions = detail.revisions || [];
      state.persistent.revision = detail.revision;
      state.persistent.conflict = {
        message: 'An existing server draft for this figure differs from your local edits. Choose which version to keep.',
        currentRevision: detail.revision, currentStatus: detail.status, current: detail,
      };
      state.persistent.saveState = 'conflict';
      state.persistent.busy = false;
      state.persistent.token = token;
      state.serverBaselineSig = serverSig;
      syncDirty(state);
      renderPersistentPanel(state);
      updateManagerForImport(state.importRef);
      return false;
    } catch (error) {
      if (token !== state.persistent?.token) return false;
      state.persistent = { ...(state.persistent || {}), id: null, busy: false, saveState: 'error', error: error?.message || 'Could not save draft to server.', errorAction: 'save', revertTarget: null };
      renderPersistentPanel(state);
      updateManagerForImport(state.importRef);
      return false;
    }
  }
  async function savePersistentDraft(state, options = {}) {
    const p = state.persistent;
    if (!p?.id) return startPersistentDraft(state);
    if (p.busy || p.validating || p.approving || p.reverting) return false;
    if (p.conflict && !options.clearConflict) {
      if (typeof toast === 'function') toast('Resolve the save conflict before saving again.');
      return false;
    }
    clearAutosave(state);
    const baseRevision = options.baseRevision != null ? options.baseRevision : p.revision;
    const token = ++p.token;
    p.busy = true;
    p.saveState = 'saving';
    p.error = '';
    p.errorAction = '';
    if (options.clearConflict) p.conflict = null;
    const submittedGraph = serializeDraftForServer(state.draft);
    const submittedSig = serverGraphSignature(submittedGraph);
    renderPersistentPanel(state);
    updateManagerForImport(state.importRef);
    try {
      const response = await api(`raster/drafts/${p.id}/save`, {
        edited_graph: submittedGraph,
        base_revision: baseRevision,
        kind: options.kind === 'auto' ? 'auto' : 'manual',
        note: options.kind === 'auto' ? 'Autosave' : (options.note || 'Manual save'),
      });
      if (token !== p.token || state.persistent !== p) return false;
      const detail = response?.draft;
      if (!detail) throw Error('Server did not return the saved draft.');
      const next = persistentFromDetail(detail, p);
      next.saveState = 'saved';
      state.persistent = next;
      state.serverBaselineSig = serverGraphSignature(detail.edited_graph || {});
      syncDirty(state);
      renderPersistentPanel(state);
      refreshComparePanel(state);
      updateManagerForImport(state.importRef);
      if (options.kind === 'manual' && !options.quiet && typeof toast === 'function') {
        toast(`Draft saved to server · revision ${detail.revision}.`);
      }
      return true;
    } catch (error) {
      if (token !== p.token || state.persistent !== p) return false;
      await handlePersistentError(state, error, 'save');
      return false;
    }
  }
  async function validatePersistentDraft(state) {
    if (!state.persistent?.id || state.persistent.busy || state.persistent.validating || state.persistent.approving || state.persistent.reverting) return false;
    if (state.persistent.conflict) return false;
    if (state.dirty) {
      const saved = await savePersistentDraft(state, { kind: 'manual', quiet: true });
      if (!saved || !state.persistent?.id || state.persistent.conflict) return false;
    }
    const p = state.persistent;
    if (p.conflict) return false;
    clearAutosave(state);
    const token = ++p.token;
    p.validating = true;
    p.error = '';
    p.errorAction = '';
    renderPersistentPanel(state);
    updateManagerForImport(state.importRef);
    try {
      const response = await api(`raster/drafts/${p.id}/validate`, { base_revision: p.revision });
      if (token !== p.token || state.persistent !== p) return false;
      const detail = response?.draft;
      if (!detail) throw Error('Server did not return validation results.');
      state.persistent = persistentFromDetail(detail, p);
      state.serverBaselineSig = draftSignature(state.draft);
      syncDirty(state);
      renderPersistentPanel(state);
      refreshComparePanel(state);
      updateManagerForImport(state.importRef);
      if (typeof toast === 'function') {
        toast(detail.status === 'ready_for_review' ? 'Backend validation passed. Status: Ready for review.' : 'Backend validation requires attention.');
      }
      return true;
    } catch (error) {
      if (token !== p.token || state.persistent !== p) return false;
      await handlePersistentError(state, error, 'validate');
      return false;
    }
  }
  async function approvePersistentDraft(state) {
    const p = state.persistent;
    if (!p?.id || p.busy || p.approving || p.reverting) return false;
    if (p.conflict) return false;
    if (state.dirty) {
      if (typeof toast === 'function') toast('Save and validate local changes before approval.');
      return false;
    }
    clearAutosave(state);
    const token = ++p.token;
    p.approving = true;
    p.error = '';
    p.errorAction = '';
    renderPersistentPanel(state);
    updateManagerForImport(state.importRef);
    try {
      const response = await api(`raster/drafts/${p.id}/approve`, {
        approve: true, confirm_reviewed: true, base_revision: p.revision,
      });
      if (token !== p.token || state.persistent !== p) return false;
      const detail = response?.draft;
      if (!detail) throw Error('Server did not return the approved draft.');
      const next = persistentFromDetail(detail, p);
      next.reviewPayload = response?.review_payload || detail.review_payload || {};
      next.approvalOpen = false;
      state.persistent = next;
      state.serverBaselineSig = draftSignature(state.draft);
      syncDirty(state);
      renderPersistentPanel(state);
      refreshSidePanels(state);
      refreshComparePanel(state);
      updateManagerForImport(state.importRef);
      if (typeof toast === 'function') toast(`Instructor approved revision ${detail.revision}. Not published; create a lab draft explicitly if needed.`);
      return true;
    } catch (error) {
      if (token !== p.token || state.persistent !== p) return false;
      await handlePersistentError(state, error, 'approve');
      return false;
    }
  }
  async function revertPersistentDraft(state, revisionNumber, options = {}) {
    const p = state.persistent;
    if (!p?.id || p.busy || p.reverting) return false;
    if (p.conflict) return false;
    if (typeof confirm === 'function' && !options.skipConfirm && !confirm(`Revert this draft to revision ${revisionNumber}? This creates a new revision and clears validation and approval.`)) return false;
    clearAutosave(state);
    const token = ++p.token;
    p.reverting = true;
    p.error = '';
    p.errorAction = '';
    p.revertTarget = Number(revisionNumber);
    renderPersistentPanel(state);
    try {
      const response = await api(`raster/drafts/${p.id}/revert`, {
        revision: Number(revisionNumber), base_revision: p.revision,
      });
      if (token !== p.token || state.persistent !== p) return false;
      const detail = response?.draft;
      if (!detail) throw Error('Server did not return the reverted draft.');
      applyServerDetailToState(state, detail, { loadGraph: true });
      if (typeof toast === 'function') toast(`Draft reverted to revision ${revisionNumber} as new revision ${detail.revision}.`);
      return true;
    } catch (error) {
      if (token !== p.token || state.persistent !== p) return false;
      await handlePersistentError(state, error, 'revert');
      return false;
    }
  }
  async function retryFailedPersistentAction(state) {
    const p = state.persistent;
    if (!p) return false;
    const action = p.errorAction || 'save';
    if (!p.id) return startPersistentDraft(state);
    if (action === 'validate') return validatePersistentDraft(state);
    if (action === 'revert' && p.revertTarget != null) return revertPersistentDraft(state, p.revertTarget, { skipConfirm: true });
    if (action === 'approve') {
      if (p.status === 'ready_for_review' && p.validationFresh && p.canApprove && !state.dirty && !p.conflict) {
        p.error = '';
        p.errorAction = '';
        p.saveState = 'saved';
        p.approvalOpen = true;
        renderPersistentPanel(state);
        return true;
      }
      return false;
    }
    return savePersistentDraft(state, { kind: 'manual' });
  }
  function dismissPersistentError(state) {
    const p = state.persistent;
    if (!p) return;
    p.error = '';
    p.errorAction = '';
    p.saveState = p.id ? 'saved' : 'local';
    renderPersistentPanel(state);
    updateManagerForImport(state.importRef);
  }
  async function reloadLatestConflict(state) {
    const p = state.persistent;
    if (!p?.id) return false;
    if (typeof confirm === 'function' && !confirm('Discard your local unsaved changes and load the latest server revision?')) return false;
    clearAutosave(state);
    try {
      const response = await api(`raster/drafts/${p.id}`);
      const detail = response?.draft;
      if (!detail) throw Error('Could not reload the server draft.');
      applyServerDetailToState(state, detail, { loadGraph: true });
      if (typeof toast === 'function') toast(`Loaded latest server revision ${detail.revision}.`);
      return true;
    } catch (error) {
      if (state.persistent === p) {
        p.saveState = 'error';
        p.error = error?.message || 'Could not reload the server draft.';
        renderPersistentPanel(state);
      }
      return false;
    }
  }
  async function overwriteConflict(state) {
    const p = state.persistent;
    if (!p?.id) return false;
    const currentRevision = p.conflict?.currentRevision ?? p.conflict?.current?.revision ?? p.revision;
    if (typeof confirm === 'function' && !confirm(`Overwrite server revision ${currentRevision} with your local edits? This creates a new revision and clears validation and approval.`)) return false;
    p.conflict = null;
    return savePersistentDraft(state, { kind: 'manual', baseRevision: currentRevision, clearConflict: true, quiet: false });
  }
  async function useApprovedPayload(state) {
    const p = state.persistent;
    const payload = p?.reviewPayload?.assignment_payload;
    if (!payload) {
      if (typeof toast === 'function') toast('Approved review payload is not available.');
      return false;
    }
    if (typeof confirm === 'function' && !confirm('Create an unpublished lab draft from this approved payload in the normal lab creation flow?')) return false;
    try {
      const created = await api('assignments/create', payload);
      if (typeof toast === 'function') toast(created?.duplicate ? 'Opened existing lab draft.' : 'Unpublished lab draft created from approved payload.');
      if (created?.id && typeof openAssignment === 'function') {
        await openAssignment(created.id);
      }
      return true;
    } catch (error) {
      if (state.persistent === p) {
        p.saveState = 'error';
        p.error = error?.message || 'Could not create lab draft from approved payload.';
        renderPersistentPanel(state);
      }
      if (typeof toast === 'function') toast(error?.message || 'Could not create lab draft from approved payload.');
      return false;
    }
  }
  function attachSavedRasterDraft(detail) {
    if (!detail || !detail.original_figure || typeof document === 'undefined') return;
    const importedData = typeof imported !== 'undefined' ? imported : null;
    const figure = importedData?.incomplete_figures?.[0];
    if (!figure) return;
    let state = null;
    for (const candidate of allStates) {
      if (candidate.figure === figure) { state = candidate; break; }
    }
    if (!state) {
      state = getState(figure, 0, importedData);
    }
    applyServerDetailToState(state, detail, { loadGraph: true });
    if (typeof toast === 'function') toast(`Opened saved raster draft #${detail.id} · revision ${detail.revision}.`);
  }

  /* ---------- Managing many incomplete figures and saved drafts ---------- */
  function managerFor(importedData) {
    let ms = managerStates.get(importedData);
    if (!ms) {
      ms = { q: '', status: '', problemsOnly: false, libraryOpen: false, serverDrafts: [], serverLoaded: false, serverLoading: false, serverError: '', current: -1, element: null };
      managerStates.set(importedData, ms);
    }
    return ms;
  }
  function managerFigures(importedData) {
    const figures = Array.isArray(importedData?.incomplete_figures) ? importedData.incomplete_figures.filter(fig => fig && typeof fig === 'object') : [];
    return figures.map((figure, index) => {
      const state = states.get(figure) || getState(figure, index, importedData);
      const status = currentFigureStatus(state);
      const title = state.model.title || figure.title || `Figure ${index + 1}`;
      const figureLabel = state.model.figureLabel || figure.figure || '';
      const page = state.model.page || figure.page || '—';
      return {
        index, state, figure, status, statusLabel: statusLabel(status), title, figureLabel, page,
        source: state.model.sourceName || importedData?.name || '',
        searchText: [title, figureLabel, page, statusLabel(status), state.model.detectedClass || '', importedData?.name || ''].join(' ').toLowerCase(),
        dirty: state.dirty,
      };
    });
  }
  function managerProgress(entries) {
    const counts = {};
    for (const key of STATUS_ORDER) counts[key] = 0;
    for (const entry of entries) counts[entry.status] = (counts[entry.status] || 0) + 1;
    const total = entries.length;
    const approved = counts.instructor_approved || 0;
    const percent = total ? Math.round(100 * approved / total) : 0;
    return { counts, total, approved, percent, needsAttention: total - approved };
  }
  function rasterReviewManagerHtml(importedData) {
    const ms = managerFor(importedData);
    const entries = managerFigures(importedData);
    const progress = managerProgress(entries);
    const figureCount = entries.length;
    return `<section class="card raster-manager" data-raster-manager aria-label="Incomplete figure navigation and saved drafts">
      <div class="spread raster-manager-head"><div><div class="tag">Raster review queue</div><h2>Incomplete figures (${figureCount})</h2></div><div class="row"><button type="button" class="alt small" data-raster-open-library aria-expanded="false">Load saved drafts</button></div></div>
      <div class="raster-progress-row"><div class="raster-progress" role="progressbar" aria-label="Approval completion" aria-valuemin="0" aria-valuemax="${figureCount}" aria-valuenow="${progress.approved}"><div data-raster-progress-bar style="width:${progress.percent}%"></div></div><span data-raster-progress-text>${progress.approved} of ${progress.total} approved · ${progress.needsAttention} need attention</span></div>
      <div class="raster-manager-controls row">
        <input type="search" data-raster-search value="${escR(ms.q)}" placeholder="Search figures, titles or sources" aria-label="Search incomplete figures" autocomplete="off">
        <select data-raster-status-filter aria-label="Filter figures by status">
          <option value="">All statuses</option>
          ${STATUS_ORDER.map(key => `<option value="${key}" ${ms.status === key ? 'selected' : ''}>${escR(STATUS_LABELS[key])}</option>`).join('')}
        </select>
        <label class="row raster-problems-toggle"><input type="checkbox" data-raster-problems-only ${ms.problemsOnly ? 'checked' : ''}>Problems only</label>
        <div class="row raster-nav-arrows"><button type="button" class="alt small" data-raster-prev aria-label="Previous figure">↑ Previous</button><button type="button" class="alt small" data-raster-next aria-label="Next figure">Next ↓</button></div>
        <small data-raster-manager-count>Showing ${figureCount} of ${figureCount}</small>
      </div>
      <div class="raster-nav-list" data-raster-nav-list role="list">${managerNavHtml(importedData, entries, ms)}</div>
      <div class="raster-empty-filter note" data-raster-empty hidden>No figures match the current search or filter.</div>
      <div class="raster-shortcuts-hint"><small>Keys: / search · j/k next or previous figure · Ctrl+S save to server · Ctrl+Z undo</small></div>
      <div class="raster-library" data-raster-library hidden></div>
    </section>`;
  }
  function managerNavHtml(importedData, entries, ms) {
    return entries.map(entry => `<div class="raster-nav-row" role="listitem"><button type="button" class="raster-nav-item" data-raster-nav="${entry.index}" data-raster-nav-status="${escR(entry.status)}" data-raster-nav-search="${escR(entry.searchText)}" aria-current="${ms.current === entry.index ? 'true' : 'false'}"><span class="raster-nav-index">${entry.index + 1}</span><span class="raster-nav-main"><b>${escR(entry.title)}</b><small>Page ${escR(entry.page)}${entry.figureLabel ? ' · ' + escR(entry.figureLabel) : ''}${entry.dirty ? ' · unsaved local changes' : ''}</small></span><span class="pill ${statusPillClass(entry.status)}">${escR(entry.statusLabel)}</span></button></div>`).join('');
  }
  function managerMatches(entry, ms) {
    if (!entry) return false;
    if (ms.status && entry.status !== ms.status) return false;
    if (ms.problemsOnly && entry.status === 'instructor_approved') return false;
    if (ms.q && !entry.searchText.includes(ms.q)) return false;
    return true;
  }
  function updateManagerForImport(importedData) {
    if (!importedData || typeof document === 'undefined') return;
    const ms = managerFor(importedData);
    const manager = ms.element && ms.element.isConnected ? ms.element : document.querySelector('[data-raster-manager]');
    if (!manager) return;
    ms.element = manager;
    const entries = managerFigures(importedData);
    const progress = managerProgress(entries);
    const progressBar = manager.querySelector('[data-raster-progress-bar]');
    if (progressBar) progressBar.style.width = `${progress.percent}%`;
    const progressWrap = manager.querySelector('.raster-progress');
    if (progressWrap) progressWrap.setAttribute('aria-valuenow', String(progress.approved));
    const progressText = manager.querySelector('[data-raster-progress-text]');
    if (progressText) progressText.textContent = `${progress.approved} of ${progress.total} approved · ${progress.needsAttention} need attention`;
    const navList = manager.querySelector('[data-raster-nav-list]');
    if (navList) navList.innerHTML = managerNavHtml(importedData, entries, ms);
    applyManagerFilter(importedData);
    if (ms.libraryOpen) renderLibrary(importedData);
  }
  function applyManagerFilter(importedData) {
    if (!importedData || typeof document === 'undefined') return;
    const ms = managerFor(importedData);
    const manager = ms.element && ms.element.isConnected ? ms.element : document.querySelector('[data-raster-manager]');
    if (!manager) return;
    ms.element = manager;
    const query = ms.q.trim().toLowerCase();
    ms.q = query;
    const entries = managerFigures(importedData);
    const map = new Map(entries.map(entry => [entry.index, entry]));
    let visibleCount = 0;
    const visibleIndexes = [];
    manager.querySelectorAll('[data-raster-nav]').forEach(button => {
      const index = Number(button.getAttribute('data-raster-nav'));
      const match = managerMatches(map.get(index), ms);
      const row = button.closest('.raster-nav-row') || button;
      row.hidden = !match;
      button.hidden = !match;
      if (match) { visibleCount++; visibleIndexes.push(index); }
      button.setAttribute('aria-current', ms.current === index ? 'true' : 'false');
      button.classList.toggle('is-current', ms.current === index);
    });
    const host = document.getElementById('rasterReviewHost') || manager.parentElement;
    if (host) {
      host.querySelectorAll('.raster-review[data-raster-index]').forEach(root => {
        const index = Number(root.getAttribute('data-raster-index'));
        root.hidden = !managerMatches(map.get(index), ms);
      });
    }
    const countEl = manager.querySelector('[data-raster-manager-count]');
    if (countEl) countEl.textContent = `Showing ${visibleCount} of ${entries.length}`;
    const emptyEl = manager.querySelector('[data-raster-empty]');
    if (emptyEl) emptyEl.hidden = visibleCount > 0 || entries.length === 0;
    const prev = manager.querySelector('[data-raster-prev]');
    const next = manager.querySelector('[data-raster-next]');
    if (prev) prev.disabled = visibleIndexes.length === 0;
    if (next) next.disabled = visibleIndexes.length === 0;
    if (ms.libraryOpen) renderLibrary(importedData);
  }
  function navigateFigure(importedData, direction) {
    const ms = managerFor(importedData);
    const manager = ms.element && ms.element.isConnected ? ms.element : document.querySelector('[data-raster-manager]');
    if (!manager) return;
    const visible = [...manager.querySelectorAll('[data-raster-nav]')].filter(btn => !btn.closest('.raster-nav-row, .raster-nav-item')?.hidden).map(btn => Number(btn.getAttribute('data-raster-nav')));
    if (!visible.length) return;
    let pos = visible.indexOf(ms.current);
    if (pos < 0) pos = direction > 0 ? -1 : visible.length;
    const nextPos = Math.max(0, Math.min(visible.length - 1, pos + direction));
    const targetIndex = visible[nextPos];
    ms.current = targetIndex;
    manager.querySelectorAll('[data-raster-nav]').forEach(btn => {
      const current = Number(btn.getAttribute('data-raster-nav')) === targetIndex;
      btn.setAttribute('aria-current', current ? 'true' : 'false');
      btn.classList.toggle('is-current', current);
    });
    const root = document.querySelector(`.raster-review[data-raster-index="${targetIndex}"]`);
    if (root) {
      root.scrollIntoView({ block: 'start', behavior: 'smooth' });
      root.setAttribute('tabindex', '-1');
      try { root.focus({ preventScroll: true }); } catch (_) {}
    }
  }
  function libraryItemHtml(item) {
    const status = item.status || 'incomplete';
    return `<li class="raster-library-row"><div class="raster-library-main"><b>${escR(item.title || 'Raster figure')}</b><small>Draft #${escR(item.id)} · page ${escR(item.page ?? '—')} · revision ${escR(item.revision ?? '—')} · ${escR(statusLabel(status))}${item.updated ? ' · ' + escR(formatTime(item.updated)) : ''}</small></div><button type="button" class="alt small" data-raster-open-saved="${escR(item.id)}">Open</button></li>`;
  }
  function renderLibrary(importedData) {
    const ms = managerFor(importedData);
    const manager = ms.element && ms.element.isConnected ? ms.element : document.querySelector('[data-raster-manager]');
    const host = manager?.querySelector('[data-raster-library]');
    if (!host) return;
    host.hidden = !ms.libraryOpen;
    const openBtn = manager?.querySelector('[data-raster-open-library]');
    if (openBtn) {
      openBtn.setAttribute('aria-expanded', ms.libraryOpen ? 'true' : 'false');
      openBtn.textContent = ms.libraryOpen ? 'Hide saved drafts' : 'Load saved drafts';
    }
    if (!ms.libraryOpen) { host.innerHTML = ''; return; }
    if (ms.serverLoading) {
      host.innerHTML = `<div class="inline-loading raster-loading"><span class="spinner" aria-hidden="true"></span><span>Loading saved raster drafts…</span></div>`;
      return;
    }
    if (ms.serverError) {
      host.innerHTML = `<div class="note warn" role="alert"><b>Could not load saved drafts</b><p>${escR(ms.serverError)}</p><button type="button" class="alt small" data-raster-retry-library>Retry</button></div>`;
      return;
    }
    const query = ms.q ? ms.q.toLowerCase() : '';
    const items = (ms.serverDrafts || []).filter(item => {
      if (ms.status && item.status !== ms.status) return false;
      if (ms.problemsOnly && item.status === 'instructor_approved') return false;
      if (!query) return true;
      return [item.title, item.source_name, item.figure_identity, item.page, item.status].join(' ').toLowerCase().includes(query);
    });
    host.innerHTML = `<div class="raster-library-head"><b>Saved drafts on server (${items.length}${ms.serverDrafts.length !== items.length ? ' of ' + ms.serverDrafts.length : ''})</b><small>Drafts are private to your instructor account.</small></div>${items.length ? `<ul class="raster-library-list">${items.map(libraryItemHtml).join('')}</ul>` : '<p class="sm">No saved drafts match the current search/filter.</p>'}`;
  }
  async function loadSavedDraftLibrary(importedData, force = false) {
    const ms = managerFor(importedData);
    if (ms.serverLoading) return;
    if (ms.serverLoaded && !force) { renderLibrary(importedData); return; }
    ms.serverLoading = true;
    ms.serverError = '';
    renderLibrary(importedData);
    try {
      const response = await api('raster/drafts');
      if (!Array.isArray(response?.items)) throw Error('Unexpected saved drafts response.');
      ms.serverDrafts = response.items;
      ms.serverLoaded = true;
    } catch (error) {
      ms.serverError = error?.message || 'Could not load saved drafts.';
    } finally {
      ms.serverLoading = false;
      renderLibrary(importedData);
    }
  }
  async function openSavedDraft(importedData, draftId) {
    if (typeof hasUnsavedRasterDrafts === 'function' && hasUnsavedRasterDrafts()) {
      if (typeof confirm === 'function' && !confirm('You have unsaved local raster draft changes. Open a saved server draft and leave these local changes?')) return;
    }
    const ms = managerFor(importedData);
    ms.serverError = '';
    try {
      const response = await api(`raster/drafts/${draftId}`);
      const detail = response?.draft;
      if (!detail) throw Error('Saved draft was not found.');
      if (typeof showSavedRasterDraft === 'function') showSavedRasterDraft(detail);
      else if (typeof toast === 'function') toast('Saved draft loaded.');
    } catch (error) {
      ms.serverError = error?.message || 'Could not open saved draft.';
      ms.libraryOpen = true;
      renderLibrary(importedData);
    }
  }
  function bindManager(importedData) {
    if (!importedData || typeof document === 'undefined') return;
    const manager = document.querySelector('[data-raster-manager]');
    if (!manager) return;
    const ms = managerFor(importedData);
    ms.element = manager;
    applyManagerFilter(importedData);
    renderLibrary(importedData);
    manager.addEventListener('click', event => {
      const target = event.target;
      if (!target?.closest) return;
      const nav = target.closest('[data-raster-nav]');
      if (nav) {
        const index = Number(nav.getAttribute('data-raster-nav'));
        ms.current = index;
        applyManagerFilter(importedData);
        const root = document.querySelector(`.raster-review[data-raster-index="${index}"]`);
        if (root) {
          root.scrollIntoView({ block: 'start', behavior: 'smooth' });
          root.setAttribute('tabindex', '-1');
          try { root.focus({ preventScroll: true }); } catch (_) {}
        }
        return;
      }
      if (target.closest('[data-raster-prev]')) { navigateFigure(importedData, -1); return; }
      if (target.closest('[data-raster-next]')) { navigateFigure(importedData, 1); return; }
      if (target.closest('[data-raster-open-library]')) {
        ms.libraryOpen = !ms.libraryOpen;
        renderLibrary(importedData);
        if (ms.libraryOpen && !ms.serverLoaded && !ms.serverLoading) loadSavedDraftLibrary(importedData);
        return;
      }
      if (target.closest('[data-raster-retry-library]')) { loadSavedDraftLibrary(importedData, true); return; }
      const openSaved = target.closest('[data-raster-open-saved]');
      if (openSaved) { openSavedDraft(importedData, Number(openSaved.getAttribute('data-raster-open-saved'))); return; }
    });
    manager.addEventListener('input', event => {
      const target = event.target;
      if (target?.matches?.('[data-raster-search]')) {
        ms.q = target.value || '';
        applyManagerFilter(importedData);
      }
    });
    manager.addEventListener('change', event => {
      const target = event.target;
      if (!target) return;
      if (target.matches?.('[data-raster-status-filter]')) {
        ms.status = target.value || '';
        applyManagerFilter(importedData);
      } else if (target.matches?.('[data-raster-problems-only]')) {
        ms.problemsOnly = !!target.checked;
        applyManagerFilter(importedData);
      }
    });
    manager.addEventListener('keydown', event => {
      const target = event.target;
      if (target?.matches?.('[data-raster-search]') && event.key === 'Escape') {
        target.value = '';
        ms.q = '';
        applyManagerFilter(importedData);
        return;
      }
      const figureIndex = ms.current >= 0 ? ms.current : 0;
      const figure = importedData?.incomplete_figures?.[figureIndex];
      const state = figure && typeof figure === 'object' ? (states.get(figure) || getState(figure, figureIndex, importedData)) : null;
      handleReviewShortcut(importedData, state, event);
    });
  }
  function isEditableTarget(target) {
    if (!target) return false;
    const tag = String(target.tagName || '').toUpperCase();
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !!target.isContentEditable;
  }
  function handleReviewShortcut(importedData, state, event) {
    const target = event.target;
    const editable = isEditableTarget(target);
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
      if (!editable || target?.closest?.('.raster-review, .raster-manager')) {
        event.preventDefault();
        const activeState = state || [...allStates].find(candidate => candidate.dom?.root?.matches?.(':hover')) || [...allStates].find(candidate => candidate.importRef === importedData);
        if (activeState) {
          if (activeState.persistent?.id) savePersistentDraft(activeState, { kind: 'manual' });
          else startPersistentDraft(activeState);
        }
        return;
      }
    }
    if (editable) return;
    if (event.key === '/') {
      const search = document.querySelector('[data-raster-manager] [data-raster-search]');
      if (search) {
        event.preventDefault();
        search.focus();
        search.select?.();
      }
      return;
    }
    if (event.key === 'j' || event.key === 'J') {
      event.preventDefault();
      navigateFigure(importedData, 1);
    } else if (event.key === 'k' || event.key === 'K') {
      event.preventDefault();
      navigateFigure(importedData, -1);
    }
  }

  /* ---------- Global handlers and lifecycle ---------- */
  function installGlobalHandlers() {
    if (globalHandlersReady || typeof document === 'undefined') return;
    globalHandlersReady = true;
    window.addEventListener('beforeunload', event => {
      if (!hasUnsavedRasterDrafts()) return;
      event.preventDefault();
      event.returnValue = '';
      return '';
    });
    document.addEventListener('keydown', event => {
      if (event.key !== 'Escape') return;
      const fullscreens = [...allStates].filter(state => state.fullscreen && state.dom?.root?.isConnected);
      if (!fullscreens.length) return;
      event.preventDefault();
      for (const state of fullscreens) toggleFullscreen(state, false);
    });
  }
  function afterRasterReviewRender(importedData) {
    if (!importedData || typeof document === 'undefined') return;
    const figures = Array.isArray(importedData.incomplete_figures) ? importedData.incomplete_figures : [];
    if (!figures.length) return;
    installGlobalHandlers();
    const roots = document.querySelectorAll('.raster-review[data-raster-index]');
    roots.forEach(root => {
      const index = Number(root.getAttribute('data-raster-index'));
      const figure = figures[index];
      if (!figure || typeof figure !== 'object') return;
      const state = getState(figure, index, importedData);
      bindRoot(state, root);
    });
    bindManager(importedData);
    updateManagerForImport(importedData);
    for (const state of [...allStates]) {
      if (!state.dom?.root?.isConnected) {
        if (state.resizeObserver) { try { state.resizeObserver.disconnect(); } catch (_) {} state.resizeObserver = null; }
        if (state.windowResize && typeof window !== 'undefined') {
          try { window.removeEventListener('resize', state.windowResize); } catch (_) {}
          state.windowResize = null;
        }
        state.preview.token = (state.preview.token || 0) + 1;
        state.check.token = (state.check.token || 0) + 1;
      }
    }
  }
  function rasterReviewClearSession() {
    for (const state of [...allStates]) {
      clearAutosave(state);
      if (state.persistent) state.persistent.token = (state.persistent.token || 0) + 1;
      if (state.resizeObserver) { try { state.resizeObserver.disconnect(); } catch (_) {} state.resizeObserver = null; }
      if (state.windowResize && typeof window !== 'undefined') {
        try { window.removeEventListener('resize', state.windowResize); } catch (_) {}
        state.windowResize = null;
      }
      state.preview.token = (state.preview.token || 0) + 1;
      state.check.token = (state.check.token || 0) + 1;
      state.dirty = false;
      if (state.dom?.root) state.dom.root.classList.remove('is-fullscreen');
      state.fullscreen = false;
    }
    allStates.clear();
    if (typeof document !== 'undefined') {
      document.body?.classList.remove('raster-fullscreen-open');
      document.querySelectorAll('dialog.raster-dialog').forEach(dialog => { try { dialog.close(); } catch (_) {} });
    }
  }

  const RasterApi = {
    pageInfo, pdfToSvgPoint, pdfToSvgBox, cropToPdfPoint, cropToSvgPoint, normalizedBoxToPdf,
    symbolPageBBox, buildRasterModel, createDraftFromModel, composeDraftNetlist, nextUniqueId,
    updatePinsForKind, kindInfo, classToKind, normalizeKind, messageMentionsId,
    hasUnsavedRasterDrafts, sectionHtml: rasterReviewSectionHtml, afterRender: afterRasterReviewRender,
    clearSession: rasterReviewClearSession, states, allStates,
    serializeDraftForServer, draftFromEditedGraph, localDiff, serverGraphSignature,
    applyDetail: applyServerDetailToState,
  };

  function rasterReviewSectionHtml(importedData) {
    if (!importedData || !Array.isArray(importedData.incomplete_figures) || !importedData.incomplete_figures.length) return '';
    const figures = importedData.incomplete_figures.map((figure, index) => {
      if (!figure || typeof figure !== 'object') return '';
      const state = getState(figure, index, importedData);
      return figureHtml(state);
    }).join('');
    return rasterReviewManagerHtml(importedData) + figures;
  }
  window.RasterReview = RasterApi;
  window.rasterReviewSectionHtml = rasterReviewSectionHtml;
  window.afterRasterReviewRender = afterRasterReviewRender;
  window.rasterReviewClearSession = rasterReviewClearSession;
  window.hasUnsavedRasterDrafts = hasUnsavedRasterDrafts;
  window.attachSavedRasterDraft = attachSavedRasterDraft;
})();
