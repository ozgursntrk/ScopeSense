import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';
import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';
import 'package:http/http.dart' as http;
import 'package:file_picker/file_picker.dart';
import 'package:image_picker/image_picker.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:open_filex/open_filex.dart';
import 'package:record/record.dart';
import 'package:path_provider/path_provider.dart';
import 'package:fl_chart/fl_chart.dart';

void main() => runApp(const ScopeSense());

const teal = Color(0xff007569), navy = Color(0xff102f43);
const units = {
  'vpp': 'V',
  'rms': 'V',
  'dc': 'V',
  'phase': '°',
  'gain': 'dB',
  'offset': 'V',
  'frequency': 'Hz',
  'noise': 'V',
  'thd': '%',
  'vdiv': 'V/div',
  'sdiv': 's/div',
};
String numText(dynamic n) => n is num ? n.toStringAsPrecision(5) : '—';
typedef Json = Map<String, dynamic>;

String readingLabel(Json field) {
  final f = field['frequency'];
  return f == null ? field['label'] : "${field['label']} · ${numText(f)} Hz";
}

String readingTolerance(Json field) {
  final floor = field['absolute'] ?? 0;
  final relative = "±${field['tolerance']}%";
  return floor > 0
      ? "$relative or ±$floor ${units[field['metric']]} (whichever is larger)"
      : relative;
}

bool isCircuitFile(String filename) =>
    RegExp(r'\.(asc|cir|net)$', caseSensitive: false).hasMatch(filename);

bool isGroupedLab(Json row) => row['kind'] == 'assignment';

bool isExamLocked(Json obj) {
  final pol = obj['policy'];
  return obj['mode'] == 'exam' &&
      !(pol is Map && pol['results_released'] == true);
}

bool isExpectedHidden(Json obj) {
  final pol = obj['policy'];
  return isExamLocked(obj) && !(pol is Map && pol['hide_expected'] == false);
}

String modeLabel(Json obj) {
  if (obj['mode'] == 'exam') {
    return isExamLocked(obj) ? 'Exam mode' : 'Exam · Released';
  }
  return 'Practice';
}

String catalogProgressText(Json row) {
  final done = row['done'] ?? 0;
  final count = row['count'] ?? 0;
  final fault = row['fault'] ?? '';
  if (isGroupedLab(row)) {
    final ds = row['done_sections'] ?? 0;
    final sc = row['section_count'] ?? 1;
    return "$ds/$sc sections · $done / $count measurements   $fault".trimRight();
  }
  return "$done / $count measurements   $fault".trimRight();
}

List<String> sweepValues(String text) {
  final values = text
      .split(',')
      .map((s) => s.trim())
      .where((s) => s.isNotEmpty)
      .toList();
  if (values.isEmpty || values.length > 7) {
    throw const FormatException('Enter one to seven values.');
  }
  return values;
}

Json pairOptions(Map<String, String> fields, bool reverse) {
  double number(String key) =>
      double.parse((fields[key] ?? '').trim().replaceAll(',', '.'));
  final data = <String, dynamic>{
    'input': reverse ? 'cyan' : 'yellow',
    'vdiv': number('pair_vdiv'),
    'vdiv2': number('pair_vdiv2'),
    'sdiv': number('sdiv'),
    'divx': number('dx'),
    'divy': number('dy'),
    for (final k in ['vpp', 'vpp2'])
      if ((fields['pair_$k'] ?? '').isNotEmpty) k: number('pair_$k'),
    if ((fields['crop'] ?? '').isNotEmpty)
      'crop': fields['crop']!
          .split(',')
          .map((s) => double.parse(s.trim()))
          .toList(),
  };
  if (data.values.whereType<double>().any((v) => !v.isFinite || v <= 0)) {
    throw const FormatException('Use positive scales and division counts.');
  }
  return data;
}

class ScopeSense extends StatelessWidget {
  const ScopeSense({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
    debugShowCheckedModeBanner: false,
    title: 'ScopeSense',
    theme: ThemeData(
      colorScheme: ColorScheme.fromSeed(seedColor: teal, primary: teal),
      scaffoldBackgroundColor: const Color(0xfff1f6f7),
      inputDecorationTheme: const InputDecorationTheme(
        border: OutlineInputBorder(),
        isDense: true,
        filled: true,
        fillColor: Colors.white,
      ),
      appBarTheme: const AppBarTheme(
        backgroundColor: Colors.white,
        foregroundColor: navy,
      ),
    ),
    home: const Workspace(),
  );
}

class Api {
  String base = 'http://127.0.0.1:8471', token = '';
  Future<dynamic> request(
    String path, {
    Json? json,
    File? file,
    bool binary = false,
  }) async {
    final uri = Uri.parse('$base/api/$path/');
    final headers = <String, String>{
      if (token.isNotEmpty) 'Authorization': 'Bearer $token',
    };
    http.Response response;
    if (file != null) {
      final req = http.MultipartRequest('POST', uri)..headers.addAll(headers);
      req.files.add(await http.MultipartFile.fromPath('file', file.path));
      json?.forEach((key, value) => req.fields[key] = value.toString());
      response = await http.Response.fromStream(
        await req.send().timeout(const Duration(minutes: 3)),
      );
    } else if (json == null) {
      response = await http
          .get(uri, headers: headers)
          .timeout(const Duration(seconds: 20));
    } else {
      headers['Content-Type'] = 'application/json';
      response = await http
          .post(uri, headers: headers, body: jsonEncode(json))
          .timeout(const Duration(minutes: 3));
    }
    if (response.statusCode != 200) {
      if (response.statusCode == 401) token = '';
      throw Exception(
        response.headers['content-type']?.contains('json') == true
            ? jsonDecode(utf8.decode(response.bodyBytes))['detail']
            : 'Server error ${response.statusCode}',
      );
    }
    return binary
        ? response.bodyBytes
        : jsonDecode(utf8.decode(response.bodyBytes));
  }
}

class Workspace extends StatefulWidget {
  const Workspace({super.key});
  @override
  State<Workspace> createState() => _WorkspaceState();
}

class _WorkspaceState extends State<Workspace> {
  final api = Api();
  final inputs = <String, TextEditingController>{};
  final tts = FlutterTts();
  AudioRecorder? recorder;
  File? photo;
  Uint8List? diagram;
  Json photoSettings = {};
  Json? transferResult;
  List sweepRows = [];
  bool reverseChannels = false;
  bool grounded = false;
  String modeCheck = '';
  Json? lab;
  Json? assignment;
  Json? trial;
  List experiments = [];
  int tab = 0;
  bool busy = false, recording = false;
  String reply = '', feedback = '', warning = '';
  Json get d => lab!;
  TextEditingController controller(String key, [dynamic initial]) =>
      inputs.putIfAbsent(
        key,
        () => TextEditingController(text: initial?.toString() ?? ''),
      );
  String val(String key) => controller(key).text.trim();
  @override
  void dispose() {
    for (final c in inputs.values) {
      c.dispose();
    }
    recorder?.dispose();
    tts.stop();
    super.dispose();
  }

  void notify(String s) {
    if (mounted) {
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text(s)));
    }
  }

  Future<void> run(Future<void> Function() action) async {
    if (busy) return;
    setState(() => busy = true);
    try {
      await action();
    } on SocketException {
      notify(
        'Cannot reach the computer. Start ScopeSense and check the USB connection.',
      );
    } catch (e) {
      notify(e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) {
        setState(() => busy = false);
      }
    }
  }

  Future<dynamic> act(
    String name, [
    Json? data,
    File? file,
    bool bytes = false,
  ]) => api.request(
    'labs/${d['id']}/$name',
    json: data ?? {},
    file: file,
    binary: bytes,
  );
  Future<void> refresh() async {
    final value = await api.request('labs');
    experiments = value['items'];
    lab = null;
    assignment = null;
  }

  Future<void> login() async {
    api.base = val('host').replaceAll(RegExp(r'/+$'), '');
    final uri = Uri.parse(api.base);
    if (uri.scheme != 'https' &&
        !['localhost', '127.0.0.1', '10.0.2.2'].contains(uri.host)) {
      throw Exception('Use HTTPS for remote servers.');
    }
    final a = await api.request(
      'login',
      json: {'username': val('user'), 'password': val('pass')},
    );
    if (a['staff'] == true) {
      throw Exception('Use the instructor workspace in your computer browser.');
    }
    api.token = a['token'];
    controller('pass').clear();
    await refresh();
  }

  void _resetSectionState({bool keepTab = false}) {
    for (final key
        in inputs.keys
            .where((k) => !['user', 'pass', 'host', 'overall_notes'].contains(k))
            .toList()) {
      inputs.remove(key)?.dispose();
    }
    diagram = null;
    transferResult = null;
    sweepRows = [];
    photoSettings = {};
    modeCheck = '';
    if (!keepTab) tab = 0;
    photo = null;
    trial = null;
    circuitNote = '';
    feedback = '';
    reply = '';
    warning = '';
  }

  Future<void> open(int id) async {
    final value = await api.request('labs/$id');
    inputs.remove('overall_notes')?.dispose();
    assignment = null;
    lab = value;
    _resetSectionState();
  }

  Future<void> openAssignment(int id, [int? sectionId]) async {
    final path = sectionId == null
        ? 'assignments/$id'
        : 'assignments/$id/section/$sectionId';
    final value = await api.request(path);
    final switching = assignment != null && assignment!['id'] == id;
    assignment = value;
    lab = value['active_section'];
    if (!switching) {
      inputs.remove('overall_notes')?.dispose();
      controller('overall_notes', value['notes'] ?? '');
    }
    _resetSectionState(keepTab: switching);
  }

  Widget input(
    String key,
    String label, {
    dynamic initial,
    int lines = 1,
    bool secret = false,
  }) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 8),
    child: TextField(
      controller: controller(key, initial),
      obscureText: secret,
      minLines: lines,
      maxLines: lines == 1 ? 1 : lines + 4,
      decoration: InputDecoration(labelText: label),
      autocorrect: false,
    ),
  );
  Widget button(
    String text,
    Future<void> Function() action, {
    bool outline = false,
  }) => Padding(
    padding: const EdgeInsets.only(top: 6, bottom: 4, right: 5),
    child: outline
        ? OutlinedButton(onPressed: () => run(action), child: Text(text))
        : FilledButton(onPressed: () => run(action), child: Text(text)),
  );
  Widget heading(String text) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: Text(
      text,
      style: const TextStyle(
        fontSize: 20,
        fontWeight: FontWeight.w700,
        color: navy,
      ),
    ),
  );
  Widget card(List<Widget> children) => Container(
    width: double.infinity,
    margin: const EdgeInsets.only(bottom: 14),
    padding: const EdgeInsets.all(17),
    decoration: BoxDecoration(
      color: Colors.white,
      borderRadius: BorderRadius.circular(18),
      border: Border.all(color: const Color(0xffdbe7eb)),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    ),
  );
  Widget chart(List ref, List data, {bool log = false, bool phase = false}) {
    LineChartBarData series(List values, Color color) => LineChartBarData(
      spots: [
        for (final pair in values)
          FlSpot(
            log ? math.log(pair[0]) / math.ln10 : pair[0] * 1000.0,
            pair[1].toDouble(),
          ),
      ],
      color: color,
      isCurved: false,
      barWidth: 2,
      dotData: FlDotData(show: log && values == data),
    );
    return Container(
      padding: const EdgeInsets.all(18),
      margin: const EdgeInsets.only(bottom: 15),
      decoration: BoxDecoration(
        color: navy,
        borderRadius: BorderRadius.circular(16),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            phase
                ? 'Phase · degrees vs log₁₀(Hz)'
                : log
                ? 'AC gain · dB vs log₁₀(Hz)'
                : 'Output · V vs ms',
            style: const TextStyle(
              color: Colors.white,
              fontWeight: FontWeight.bold,
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: 154,
            child: LineChart(
              LineChartData(
                lineBarsData: [
                  series(ref, const Color(0xff54e1c6)),
                  if (data.isNotEmpty) series(data, Colors.orangeAccent),
                ],
                titlesData: const FlTitlesData(show: false),
                borderData: FlBorderData(show: false),
                gridData: FlGridData(
                  getDrawingHorizontalLine: (_) =>
                      const FlLine(color: Color(0xff23495d), strokeWidth: 1),
                  getDrawingVerticalLine: (_) =>
                      const FlLine(color: Color(0xff23495d), strokeWidth: 1),
                ),
              ),
              duration: Duration.zero,
            ),
          ),
          const SizedBox(height: 10),
          Text(
            data.isEmpty
                ? 'Teal · ngspice'
                : 'Teal · ngspice     Orange · comparison',
            style: const TextStyle(fontSize: 12, color: Colors.white70),
          ),
        ],
      ),
    );
  }

  List<Widget> signIn() => [
    const SizedBox(height: 34),
    const Icon(Icons.monitor_heart_outlined, size: 74, color: teal),
    const SizedBox(height: 20),
    card([
      heading('Student workspace'),
      const Text('Connect to your analog electronics lab.'),
      const SizedBox(height: 10),
      input('user', 'Username', initial: 'student'),
      input('pass', 'Password', secret: true),
      input('host', 'Computer API', initial: api.base),
      button('Open workspace', login),
      const Text(
        'For USB, start ScopeSense on the computer and forward port 8471 with adb reverse.',
        style: TextStyle(color: Colors.blueGrey),
      ),
    ]),
  ];
  List<Widget> catalog() => [
    heading('My experiments'),
    for (final row in experiments)
      card([
        if ((row['course'] ?? '').isNotEmpty ||
            isGroupedLab(row) ||
            row['mode'] == 'exam')
          Text(
            [
              if ((row['course'] ?? '').isNotEmpty) row['course'],
              if (isGroupedLab(row)) "${row['section_count']} sections",
              if (row['mode'] == 'exam') modeLabel(row),
            ].join(' · '),
            style: TextStyle(
              color: row['mode'] == 'exam' ? Colors.orange.shade900 : teal,
              fontWeight: FontWeight.bold,
            ),
          ),
        heading(row['title']),
        Text(row['summary'] ?? ''),
        const SizedBox(height: 16),
        LinearProgressIndicator(
          value: (row['count'] ?? 0) > 0
              ? ((row['done'] ?? 0) / row['count']).clamp(0.0, 1.0).toDouble()
              : 0.0,
          color: teal,
        ),
        const SizedBox(height: 8),
        Text(catalogProgressText(row)),
        button(
          (row['done'] ?? 0) > 0 ? 'Resume lab  →' : 'Open lab  →',
          () async => isGroupedLab(row)
              ? openAssignment(row['id'])
              : open(row['id']),
        ),
      ]),
  ];
  List<Widget> measurements() {
    final hide = isExpectedHidden(d);
    return [
      if (isExamLocked(d))
        card([
          Text(
            'Exam mode active · Expected values, reference curves, and direct answers are hidden until your instructor releases results.',
            style: TextStyle(
              color: Colors.orange.shade900,
              fontWeight: FontWeight.w600,
            ),
          ),
        ]),
      if (!hide && d['simulation']?['wave'] != null)
        chart(d['simulation']['wave'], d['analysis']['wave'] ?? []),
      for (int i = 0; i < d['readings'].length; i++)
        measurement(i, d['readings'][i], d['values']['$i']),
      card([
        heading('Recent attempts'),
        for (final v in d['history'].take(15))
          Text(
            "${readingLabel(d['readings'][v['idx']])} · ${numText(v['value'])} · ${v['status']}",
          ),
      ]),
    ];
  }

  Widget measurement(int i, Json f, Json? m) {
    final key = f['metric'];
    final hide = isExpectedHidden(d);
    return card([
      heading(readingLabel(f)),
      if (!hide)
        Text(
          "Expected ${numText(f['expected'] ?? d['simulation'][key])} ${units[key]}  ·  ${readingTolerance(f)}",
        ),
      input('v$i', 'Reading (${units[key]})', initial: m?['value']),
      button('Check reading', () async {
        final r = await act('measure', {'idx': i, 'value': val('v$i')});
        d['values']['$i'] = r;
        d['history'].insert(0, {'idx': i, ...r});
      }),
      if (m != null) ...[
        Text(
          m['status'] == 'recorded'
              ? 'Recorded'
              : "${m['status']}   ${m['error'] == null ? '' : "${numText(m['error'])}% error"}",
          style: TextStyle(
            fontWeight: FontWeight.bold,
            color: m['status'] == 'inside'
                ? teal
                : m['status'] == 'outside'
                ? Colors.red.shade800
                : m['status'] == 'recorded'
                ? navy
                : Colors.orange.shade900,
          ),
        ),
        for (final tip in m['advice'] ?? []) Text(tip),
      ],
    ]);
  }

  List<Widget> prelab() => [
    for (int i = 0; i < d['questions'].length; i++)
      question(i, d['questions'][i], d['progress']['$i']),
    card([heading('Handout'), Text(d['source'])]),
  ];
  Widget question(int i, Json q, Json? p) {
    final locked = isExamLocked(d);
    final pol = (d['policy'] is Map ? d['policy'] as Map : const {});
    final aiOff = locked && pol['ai_mode'] == 'disabled';
    final maxH = locked ? math.min((pol['max_hints'] ?? 1) as int, 2) : 3;
    final level = (p?['level'] ?? 0) as int;
    final canHint =
        !aiOff &&
        maxH > 0 &&
        (locked
            ? level < maxH
            : (p != null && p['correct'] != true && level < 3));
    return card([
      heading(q['text']),
      input('q$i', "Answer (${q['unit']})", initial: p?['value']),
      button('Check answer', () async {
        d['progress']['$i'] = await act('answer', {
          'idx': i,
          'value': val('q$i'),
        });
      }),
      if (p != null) ...[
        Text(
          locked
              ? (p['submitted'] == true ? 'Recorded' : '')
              : (p['correct'] == true ? 'Correct' : 'Try again'),
        ),
        for (final tip in p['help'] ?? [])
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text(tip),
          ),
      ],
      if (canHint)
        button(
          locked
              ? 'Conceptual hint ($level/$maxH)'
              : ['Concept hint', 'Method hint', 'Solution'][level],
          () async {
            d['progress']['$i'] = await act('hint', {'idx': i});
          },
          outline: true,
        ),
    ]);
  }
  Future<void> capture(ImageSource source) async {
    final pic = await ImagePicker().pickImage(
      source: source,
      maxWidth: 2200,
      maxHeight: 1800,
    );
    if (pic == null) return;
    photo = File(pic.path);
    transferResult = null;
    reverseChannels = false;
    for (final k in ['vdiv', 'vdiv2', 'vpp', 'vpp2']) {
      controller('pair_$k').clear();
    }
    warning = '';
    for (final k in screenFields) {
      controller(k).clear();
    }
    controller('color').text = 'yellow';
    controller('dx').text = '10';
    controller('dy').text = '8';
    controller('zero').text = '50';
    controller('crop').clear();
    photoSettings = {};
    grounded = false;
    final m = await act('read', {}, photo);
    photoSettings = m;
    for (final k in ['vdiv', 'vdiv2', 'vpp', 'vpp2']) {
      controller('pair_$k').text = m[k]?.toString() ?? '';
    }
    controller('dx').text = m['divx'].toString();
    controller('dy').text = m['divy'].toString();
    for (final k in screenFields) {
      controller(k).text = m[k]?.toString() ?? '';
    }
  }

  static const screenFields = [
    'vdiv',
    'sdiv',
    'frequency',
    'vpp',
    'offset',
    'rms',
  ];
  Future<void> compareChannels() async {
    transferResult = null;
    final opts = pairOptions({
      for (final k in [
        'sdiv',
        'dx',
        'dy',
        'crop',
        'pair_vdiv',
        'pair_vdiv2',
        'pair_vpp',
        'pair_vpp2',
      ])
        k: val(k),
    }, reverseChannels);
    transferResult = await act('transfer', {
      'options': jsonEncode(opts),
    }, photo);
  }

  Future<void> confirm(bool trace) async {
    final opts = {
      for (final k in screenFields)
        if (val(k) != '') k: double.parse(val(k).replaceAll(',', '.')),
    };
    final a = trace
        ? await act('trace', {
            'options': jsonEncode({
              ...opts,
              'channel': val('color'),
              'grounded': grounded,
              if (val('crop').isNotEmpty)
                'crop': val('crop')
                    .split(',')
                    .map((s) => double.parse(s.trim()))
                    .toList(),
              'divx': val('dx'),
              'divy': val('dy'),
              'zero': val('zero'),
            }),
          }, photo)
        : await act('confirm', opts);
    warning = a['warning'] ?? '';
    if (warning.isEmpty) {
      d['analysis'] = a;
      photo = null;
    }
  }

  List<Widget> scope() {
    final a = d['analysis'];
    final hide = isExpectedHidden(d);
    final locked = isExamLocked(d);
    final captureOnly =
        locked && !(d['policy'] is Map && d['policy']['allow_photo_metrics'] == true);
    return [
      if (!hide && d['simulation']?['wave'] != null)
        chart(d['simulation']['wave'], a['wave'] ?? []),
      card([
        heading('Capture a trace'),
        Text(
          captureOnly
              ? 'Exam capture-only mode: take a photo as evidence and record your own instrument readings manually.'
              : 'Frame the grid and the channel settings. Keep the sensor parallel to the display.',
        ),
        Wrap(
          children: [
            button('Camera', () async => capture(ImageSource.camera)),
            button(
              'Gallery',
              () async => capture(ImageSource.gallery),
              outline: true,
            ),
            button('CSV', () async {
              final files = await FilePicker.pickFiles(
                type: FileType.custom,
                allowedExtensions: ['csv'],
              );
              if (files.isNotEmpty && files.first.path != null) {
                d['analysis'] = await act('csv', {}, File(files.first.path!));
                photo = null;
                warning = '';
              }
            }, outline: true),
          ],
        ),
        if (photo != null) ...[
          Image.file(photo!),
          if (photoSettings['preview'] != null)
            Image.memory(base64Decode(photoSettings['preview'])),
          Text(
            photoSettings['message'] ??
                'Review the instrument readings before saving.',
          ),
          Wrap(
            children: [
              for (final color in ['yellow', 'cyan', 'green', 'magenta'])
                ChoiceChip(
                  label: Text(color),
                  selected: val('color') == color,
                  onSelected: (_) {
                    setState(() {
                      controller('color').text = color;
                      grounded = false;
                      for (final k in screenFields.where((s) => s != 'sdiv')) {
                        controller(k).text =
                            (color == 'yellow'
                                    ? photoSettings[k]
                                    : color == 'cyan'
                                    ? photoSettings['${k}2']
                                    : null)
                                ?.toString() ??
                            '';
                      }
                    });
                  },
                ),
            ],
          ),
          for (final k in screenFields) input(k, '$k (${units[k]})'),
          button('Confirm readings', () async => confirm(false)),
          if (!captureOnly) ...[
            CheckboxListTile(
              value: grounded,
              onChanged: (v) => setState(() => grounded = v ?? false),
              title: const Text('Zero line verified for DC and RMS'),
            ),
            input(
              'crop',
              'Optional original crop % (left, top, right, bottom)',
            ),
            input('dx', 'Horizontal divisions', initial: 10),
            input('dy', 'Vertical divisions', initial: 8),
            input('zero', 'Zero line from top (%)', initial: 50),
            button('Extract waveform', () async => confirm(true), outline: true),
            ExpansionTile(
              title: const Text('Two-channel gain and phase'),
              children: [
                const Text(
                  'Check seconds per division and crop above. The two signals must share a timebase. This preview is temporary.',
                ),
                input('pair_vdiv', 'Yellow V/div'),
                input('pair_vdiv2', 'Cyan V/div'),
                input('pair_vpp', 'Yellow Vpp (optional)'),
                input('pair_vpp2', 'Cyan Vpp (optional)'),
                SwitchListTile(
                  title: Text(
                    reverseChannels ? 'Cyan → Yellow' : 'Yellow → Cyan',
                  ),
                  value: reverseChannels,
                  onChanged: (v) => setState(() {
                    reverseChannels = v;
                    transferResult = null;
                  }),
                ),
                button('Measure transfer', compareChannels),
                if (transferResult case final Json pair) ...[
                  Text(
                    "${numText(pair['gain'])} dB · ${numText(pair['phase'])}° · ${numText(pair['frequency'])} Hz",
                  ),
                  Text(
                    "Input ${numText(pair['input_vpp'])} Vpp · Output ${numText(pair['output_vpp'])} Vpp",
                  ),
                  if (pair['warning'] != '') Text(pair['warning']),
                  const Text('Mean removed · teal output and orange input'),
                  chart(
                    [
                      for (final p in pair['samples']) [p[0], p[2]],
                    ],
                    [
                      for (final p in pair['samples']) [p[0], p[1]],
                    ],
                  ),
                ],
              ],
            ),
          ],
          if (warning.isNotEmpty)
            Text(warning, style: const TextStyle(color: Colors.red)),
        ],
      ]),
      if (a['label'] != null)
        card([
          heading(a['label']),
          if (a['capture'] != null)
            Text(
              "${a['capture']['style']} · ${a['capture']['channel']} · ${(a['capture']['coverage'] * 100).round()}% of columns observed",
            ),
          for (final k in a['metrics'].keys)
            Text("$k   ${numText(a['metrics'][k])} ${units[k] ?? ''}"),
          for (final tip in a['advice']) Text('• $tip'),
          if (a['model'] != null) Text("Synthetic CNN: ${a['model']['label']}"),
        ]),
    ];
  }

  Future<void> export(String ext) async {
    if (ext == 'pdf') {
      if (assignment != null) {
        await saveAssignmentProgress();
      } else {
        await saveNotes();
      }
    }
    final isGroupedPdf = ext == 'pdf' && assignment != null;
    final file = File(
      '${(await getTemporaryDirectory()).path}/ScopeSense-${isGroupedPdf ? 'Lab-${assignment!['id']}' : d['id']}.$ext',
    );
    await file.writeAsBytes(
      isGroupedPdf
          ? await api.request(
              'assignments/${assignment!['id']}/report',
              json: {},
              binary: true,
            )
          : await act(ext == 'pdf' ? 'report' : ext, {}, null, true),
    );
    final result = await OpenFilex.open(file.path);
    if (result.type != ResultType.done) {
      notify(result.message);
    }
  }

  String circuitNote = '';
  Future<void> importDrawing(bool camera) async {
    Json result;
    if (camera) {
      final file = await ImagePicker().pickImage(
        source: ImageSource.camera,
        maxWidth: 2200,
      );
      if (file == null) return;
      result = await act('rebuild', {}, File(file.path));
    } else {
      final files = await FilePicker.pickFiles();
      if (files.isEmpty || files.first.path == null) return;
      final file = File(files.first.path!);
      result = await act(
        isCircuitFile(file.path) ? 'uploadasc' : 'rebuild',
        {},
        file,
      );
    }
    controller('net').text = result['netlist'] ?? '';
    circuitNote = (result['warnings'] ?? []).join('\n');
    trial = result['simulation'];
  }

  List<Widget> circuit() {
    final locked = isExamLocked(d);
    final canExplore =
        !locked || (d['policy'] is Map && d['policy']['allow_exploration'] == true);
    if (!canExplore) {
      return [
        card([
          heading("Circuit under test"),
          if (diagram == null)
            button('Show schematic', () async {
              diagram = await act('diagram', {}, null, true);
            })
          else
            SizedBox(
              height: 300,
              child: InteractiveViewer(
                minScale: 1,
                maxScale: 6,
                child: Image.memory(diagram!, fit: BoxFit.contain),
              ),
            ),
          const SizedBox(height: 8),
          const Text(
            'Simulator exploration tools and reference Bode curves are disabled during Exam mode.',
          ),
        ]),
        card([
          heading('Bode measurement'),
          input('hz', 'Frequency (Hz)', initial: 1000),
          input('gain', 'Gain (dB)'),
          button('Add point', () async {
            d['bode'] = await act('bode', {
              'frequency': val('hz'),
              'gain': val('gain'),
            });
          }),
          for (final pt in d['bode']) Text("${pt[0]} Hz  ·  ${pt[1]} dB"),
        ]),
      ];
    }
    return [
      card([
      heading("Circuit under test"),
      if ((d['course'] ?? '').isNotEmpty) Text(d['source']),
      if (diagram == null)
        button('Show schematic', () async {
          diagram = await act('diagram', {}, null, true);
        })
      else ...[
        const Text('Pinch to zoom'),
        SizedBox(
          height: 300,
          child: InteractiveViewer(
            minScale: 1,
            maxScale: 6,
            child: Image.memory(diagram!, fit: BoxFit.contain),
          ),
        ),
      ],
      if (d['simulation']['nodes'] != null) ...[
        heading('DC operating point'),
        Wrap(
          spacing: 12,
          runSpacing: 6,
          children: [
            for (final entry in (d['simulation']['nodes'] as Map).entries)
              Text("${entry.key}  ${numText(entry.value)} V"),
          ],
        ),
      ],
      if (d['simulation']['band'] != null)
        Text(
          "−3 dB crossings · ${numText(d['simulation']['band']['low_hz'])} / ${numText(d['simulation']['band']['high_hz'])} Hz",
        ),
      if (d['netlist'].contains('VCM '))
        button('Compare common mode', () async {
          final r = await act('sweep', {'name': '', 'mode': 'common'});
          modeCheck =
              "Differential ${numText(r['diff'])} dB · Common ${numText(r['common'])} dB · CMRR ${numText(r['cmrr'])} dB";
        }),
      if (modeCheck.isNotEmpty) Text(modeCheck),
    ]),
    if (d['simulation']['drive'] != null) ...[
      const Text('Teal output · Orange input'),
      chart(d['simulation']['wave'], d['simulation']['drive']),
    ],
    card([
      heading('Component sweep'),
      const Text(
        'Change one component on a temporary copy of the approved netlist. Tap a value to preview its effect.',
      ),
      input(
        'sweepName',
        'Component',
        initial:
            RegExp(
              r'^R\w+',
              multiLine: true,
            ).firstMatch(d['netlist'])?.group(0) ??
            'V1',
      ),
      input('sweepValues', 'Values separated by commas'),
      button('Run sweep', () async {
        sweepRows = [];
        sweepRows = await act('sweep', {
          'name': val('sweepName'),
          'values': sweepValues(val('sweepValues')),
        });
        trial = sweepRows.first;
        circuitNote = 'Component sweep · temporary simulation';
      }),
      for (final r in sweepRows)
        TextButton(
          onPressed: () => setState(() {
            trial = r;
            circuitNote = "Sweep · ${r['value']}";
          }),
          child: Text(
            "${r['value']} · ${numText(r['vpp'])} Vpp · ${numText(r['gain'])} dB · ${numText(r['phase'])}°",
          ),
        ),
      if (sweepRows.contains(trial))
        chart(d['simulation']['wave'], trial!['wave']),
    ]),
    card([
      heading('Rebuild a schematic'),
      const Text(
        'Photograph a diagram or load a corrected ASC. Check the nodes before simulating.',
      ),
      Wrap(
        children: [
          button('Camera', () async => importDrawing(true), outline: true),
          button(
            'Image, ASC, CIR or NET',
            () async => importDrawing(false),
            outline: true,
          ),
        ],
      ),
      if (circuitNote.isNotEmpty) Text(circuitNote),
      input('net', 'Working netlist', initial: d['netlist'], lines: 5),
      Wrap(
        children: [
          button('Run ngspice', () async {
            trial = (await act('drawing', {
              'netlist': val('net'),
            }))['simulation'];
            circuitNote =
                'Temporary simulation. The approved circuit is unchanged.';
          }),
          button('Run LTspice', () async {
            trial = await act('ltspice', {'netlist': val('net')});
            circuitNote =
                "RMS difference from ngspice: ${numText(trial!['difference'])} V";
          }, outline: true),
        ],
      ),
      if (trial != null && !sweepRows.contains(trial))
        chart(d['simulation']['wave'], trial!['wave']),
    ]),
    chart(d['simulation']['ac'], d['bode'], log: true),
    chart(
      [
        for (final p in d['simulation']['ac']) [p[0], p[2]],
      ],
      [],
      log: true,
      phase: true,
    ),
    card([
      heading('Bode measurement'),
      input('hz', 'Frequency (Hz)', initial: 1000),
      input('gain', 'Gain (dB)'),
      button('Add point', () async {
        d['bode'] = await act('bode', {
          'frequency': val('hz'),
          'gain': val('gain'),
        });
      }),
      for (final pt in d['bode']) Text("${pt[0]} Hz  ·  ${pt[1]} dB"),
    ]),
    card([
      heading('What if…'),
      SelectableText(
        d['netlist'],
        style: const TextStyle(fontFamily: 'monospace'),
      ),
      input('part', 'Component', initial: 'R1'),
      input('new', 'New value', initial: '2.2k'),
      button('Simulate', () async {
        trial = await act('whatif', {'name': val('part'), 'value': val('new')});
      }),
      if (trial != null) ...[
        Text("Modified output ${numText(trial!['vpp'])} Vpp"),
        const Text('See the comparison above.'),
      ],
    ]),
    ];
  }
  int recordId = 0;
  Future<void> record() async {
    final rec = recorder ??= AudioRecorder();
    if (!recording) {
      if (!await rec.hasPermission()) {
        notify('Microphone permission is required.');
        return;
      }
      await rec.start(
        const RecordConfig(
          encoder: AudioEncoder.wav,
          numChannels: 1,
          sampleRate: 16000,
        ),
        path: '${(await getTemporaryDirectory()).path}/question.wav',
      );
      recording = true;
      final capture = ++recordId;
      Future<void>.delayed(const Duration(seconds: 40), () {
        if (mounted && recording && recordId == capture) {
          run(record);
        }
      });
    } else {
      final path = await rec.stop();
      recording = false;
      if (path != null) {
        controller('query').text = (await act('voice', {}, File(path)))['text'];
      }
    }
  }

  List<Widget> assistant() {
    final locked = isExamLocked(d);
    final aiOff = locked && d['policy']?['ai_mode'] == 'disabled';
    if (aiOff) {
      return [
        card([
          heading('Lab assistant disabled'),
          const Text('Your instructor has disabled AI assistance for this exam.'),
        ]),
      ];
    }
    return [
      card([
        heading(locked ? 'Exam conceptual hints' : 'Lab assistant'),
        Text(
          locked
              ? 'Exam mode: conceptual hints only. Direct answers and what-if simulations are disabled.'
              : 'Ask about the circuit or a recent measurement.',
        ),
        input('query', 'Your question', lines: 3),
        Wrap(
          children: [
            button(
              recording ? 'Stop recording' : 'Record question',
              record,
              outline: true,
            ),
            button(locked ? 'Request hint' : 'Ask', () async {
              final a = await act('ask', {'text': val('query')});
              reply = "${a['answer']}\n\n${a['source']}";
              for (final quote in a['citations'] ?? []) {
                reply += "\nPage ${quote['page']} · ${quote['quote']}";
              }
            }),
          ],
        ),
        if (reply.isNotEmpty) ...[
          SelectableText(reply),
          button('Read aloud', () async {
            await tts.setLanguage('en-US');
            await tts.speak(reply);
          }, outline: true),
        ],
      ]),
    ];
  }
  Future<void> saveNotes() async {
    d['notes'] = val('notes');
    await act('notes', {'text': d['notes']});
  }

  Future<void> saveAssignmentProgress({bool submit = false}) async {
    if (assignment == null) return;
    final res = await api.request(
      'assignments/${assignment!['id']}/progress',
      json: {
        'active_section_id': assignment!['active_section_id'],
        'notes': val('overall_notes'),
        'submit': submit,
      },
    );
    assignment!['notes'] = res['notes'];
    assignment!['submitted_at'] = res['submitted_at'];
  }

  List<Widget> report() => [
    if (assignment != null)
      card([
        heading('Full lab report (${assignment!['sections'].length} sections)'),
        for (int i = 0; i < assignment!['sections'].length; i++)
          Padding(
            padding: const EdgeInsets.only(bottom: 4),
            child: Text(
              "${i + 1}. ${assignment!['sections'][i]['title']} · ${assignment!['sections'][i]['done'] ?? 0}/${assignment!['sections'][i]['count']} readings",
            ),
          ),
        const SizedBox(height: 10),
        input(
          'overall_notes',
          'Overall lab discussion & interpretation',
          initial: assignment!['notes'] ?? '',
          lines: 5,
        ),
        Wrap(
          children: [
            button('Save discussion', () async {
              await saveAssignmentProgress();
              notify('Discussion saved');
            }),
            button(
              assignment!['submitted_at'] != null ? 'Submitted' : 'Submit lab',
              () async {
                await saveAssignmentProgress(submit: true);
                notify('Lab submitted');
              },
              outline: true,
            ),
          ],
        ),
        button('Open full lab PDF', () async => export('pdf')),
      ]),
    card([
      heading(
        assignment != null ? 'Current section notes' : 'Lab report draft',
      ),
      const Text(
        'Tables, available traces and errors are included. Write your own interpretation below.',
      ),
      input('notes', 'Your interpretation', initial: d['notes'], lines: 6),
      Wrap(
        children: [
          button('Save', () async {
            await saveNotes();
            notify('Notes saved');
          }),
          button('Feedback', () async {
            d['notes'] = val('notes');
            feedback = (await act('feedback', {'text': d['notes']}))['answer'];
          }, outline: true),
        ],
      ),
      if (feedback.isNotEmpty) Text(feedback),
      if (assignment == null)
        button('Open PDF draft', () async => export('pdf')),
    ]),
  ];
  @override
  Widget build(BuildContext context) {
    final inLab = api.token.isNotEmpty && lab != null;
    final pages = [measurements, prelab, scope, circuit, assistant, report];
    final body = api.token.isEmpty
        ? signIn()
        : !inLab
        ? catalog()
        : pages[tab]();
    return PopScope(
      canPop: !inLab,
      onPopInvokedWithResult: (pop, result) {
        if (!pop && !busy && !recording) {
          run(refresh);
        }
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(
            inLab
                ? (assignment != null ? assignment!['title'] : d['title'])
                : 'ScopeSense',
            style: const TextStyle(fontWeight: FontWeight.bold),
          ),
          leading: inLab
              ? IconButton(
                  icon: const Icon(Icons.arrow_back),
                  onPressed: busy || recording ? null : () => run(refresh),
                )
              : null,
          actions: [
            if (api.token.isNotEmpty && !inLab)
              IconButton(
                icon: const Icon(Icons.refresh),
                onPressed: () => run(refresh),
              ),
            if (api.token.isNotEmpty)
              IconButton(
                icon: const Icon(Icons.logout),
                onPressed: busy || recording
                    ? null
                    : () => setState(() {
                        api.token = '';
                        lab = null;
                        assignment = null;
                      }),
              ),
          ],
        ),
        body: SafeArea(
          child: Column(
            children: [
              if (busy) const LinearProgressIndicator(),
              if (inLab && assignment != null)
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
                  child: DropdownButtonFormField<int>(
                    initialValue: assignment!['active_section_id'] as int,
                    isExpanded: true,
                    decoration: const InputDecoration(
                      labelText: 'Lab section',
                      contentPadding: EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 8,
                      ),
                    ),
                    items: [
                      for (int i = 0; i < assignment!['sections'].length; i++)
                        DropdownMenuItem<int>(
                          value: assignment!['sections'][i]['id'] as int,
                          child: Text(
                            "${i + 1}. ${assignment!['sections'][i]['title']} (${assignment!['sections'][i]['done'] ?? 0}/${assignment!['sections'][i]['count']})",
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                    ],
                    onChanged: busy || recording
                        ? null
                        : (secId) {
                            if (secId != null &&
                                secId != assignment!['active_section_id']) {
                              run(
                                () => openAssignment(
                                  assignment!['id'] as int,
                                  secId,
                                ),
                              );
                            }
                          },
                  ),
                ),
              if (inLab)
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.all(8),
                  child: Row(
                    children: [
                      for (int i = 0; i < pages.length; i++)
                        Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: ChoiceChip(
                            label: Text(
                              [
                                'Measure',
                                'Pre-lab',
                                'Scope',
                                'Circuit',
                                'Assistant',
                                'Report',
                              ][i],
                            ),
                            selected: i == tab,
                            onSelected: busy || recording
                                ? null
                                : (_) => setState(() => tab = i),
                          ),
                        ),
                    ],
                  ),
                ),
              Expanded(
                child: AbsorbPointer(
                  absorbing: busy,
                  child: ListView(
                    key: ValueKey('$inLab-$tab'),
                    padding: const EdgeInsets.all(16),
                    children: body,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
