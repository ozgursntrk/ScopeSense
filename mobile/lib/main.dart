import 'dart:async';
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
const traceColors = ['yellow', 'cyan', 'green', 'magenta'];
const units = {
  'vpp': 'V',
  'rms': 'V',
  'dc': 'V',
  'phase': '°',
  'gain': 'dB',
  'offset': 'V',
  'frequency': 'Hz',
  'period': 's',
  'noise': 'V',
  'thd': '%',
  'vdiv': 'V/div',
  'sdiv': 's/div',
};
String numText(dynamic n) => n is num ? n.toStringAsPrecision(5) : '—';
typedef Json = Map<String, dynamic>;

Json asJson(dynamic value) =>
    value is Map ? Map<String, dynamic>.from(value) : <String, dynamic>{};

String metricNote(String key, Json metrics) {
  final gain = metrics['gain'];
  final vpp = metrics['vpp'];
  if (key == 'gain' &&
      gain is num &&
      vpp is num &&
      gain < -60 &&
      vpp > 0.5) {
    return 'DC cutoff · see Vpp';
  }
  return '';
}

String stepText(dynamic step) {
  if (step is Map) {
    final page = step['page'];
    final title = step['title'] ?? '';
    return '${page != null ? 'p. $page · ' : ''}$title';
  }
  return '$step';
}

Json assignmentTotals(Json obj) {
  final sections = (obj['sections'] is List)
      ? (obj['sections'] as List)
      : const [];
  var done = 0;
  var count = 0;
  var doneSections = 0;
  for (final raw in sections) {
    if (raw is! Map) continue;
    final d = raw['done'] is num ? (raw['done'] as num).toInt() : 0;
    final c = raw['count'] is num ? (raw['count'] as num).toInt() : 0;
    done += d;
    count += c;
    if (c > 0 && d >= c) doneSections++;
  }
  return {
    'done': done,
    'count': count,
    'done_sections': doneSections,
    'section_count': sections.length,
  };
}

List<String> examPolicySummary(Json obj, {bool submitted = false}) {
  final pol = asJson(obj['policy']);
  final locked = isExamLocked(obj);
  if (!locked) return const [];
  final lines = <String>[];
  if (pol['hide_expected'] == true) {
    lines.add(
      'Expected values, error percentages, reference curves and direct answers are hidden until results are released.',
    );
  }
  if (pol['ai_mode'] == 'disabled') {
    lines.add('AI assistant and hints are disabled.');
  } else {
    final hints = pol['max_hints'] ?? 1;
    lines.add('Conceptual hints only (max $hints).');
  }
  final attempts = pol['max_attempts'] ?? 0;
  if (attempts is num && attempts > 0) {
    lines.add('Attempt limit: ${attempts.toInt()} per item.');
  }
  if (pol['allow_photo_metrics'] == false) {
    lines.add('Oscilloscope photo metrics are capture-only; enter readings manually.');
  }
  if (pol['allow_exploration'] == false) {
    lines.add('Simulator exploration tools are disabled.');
  }
  if (submitted) lines.add('Submitted. Exam responses are locked.');
  return lines;
}

String eeDeviceSummary(Map device) {
  final name = device['name'] ?? 'Device';
  final model = device['model'];
  final region = device['region'] ?? 'Unknown';
  final bias = device['vbe'] != null
      ? 'Vbe ${numText(device['vbe'])} V · Vce ${numText(device['vce'])} V'
      : device['vgs'] != null
      ? 'Vgs ${numText(device['vgs'])} V · Vds ${numText(device['vds'])} V'
      : '';
  return [
    '$name${model != null ? ' ($model)' : ''}',
    '$region',
    if (bias.isNotEmpty) bias,
  ].join(' · ');
}

List<String> circuitDefaults(String netlist) {
  final part =
      RegExp(r'^R\w+', multiLine: true).firstMatch(netlist)?.group(0) ?? 'V1';
  var value = '';
  for (final raw in netlist.split(RegExp(r'\r?\n'))) {
    final line = raw.trim();
    if (RegExp(
      '^${RegExp.escape(part)}\\s',
      caseSensitive: false,
    ).hasMatch(line)) {
      final parts = line.split(RegExp(r'\s+'));
      if (parts.length > 3) value = parts.last;
      break;
    }
  }
  return [part, value.isEmpty ? '2.2k' : value];
}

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

Json pairOptions(
  Map<String, String> fields,
  bool reverse, {
  String? input,
  String? output,
}) {
  double number(String key) =>
      double.parse((fields[key] ?? '').trim().replaceAll(',', '.'));
  final inColor = input ?? (reverse ? 'cyan' : 'yellow');
  final outColor = output ?? (reverse ? 'yellow' : 'cyan');
  if (!traceColors.contains(inColor) || !traceColors.contains(outColor)) {
    throw const FormatException(
      'Select yellow, cyan, green or magenta for each trace.',
    );
  }
  if (inColor == outColor) {
    throw const FormatException('Select two different trace colours.');
  }
  final data = <String, dynamic>{
    'input': inColor,
    'output': outColor,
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
      var detail = 'Server error ${response.statusCode}';
      if (response.headers['content-type']?.contains('json') == true) {
        try {
          final body = jsonDecode(utf8.decode(response.bodyBytes));
          if (body is Map && body['detail'] != null) {
            detail = body['detail'].toString();
          }
        } catch (_) {
          detail = 'Request failed (${response.statusCode}). Check the file and retry.';
        }
      }
      throw Exception(detail);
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
  Json? toleranceRun;
  String transferInput = 'yellow', transferOutput = 'cyan';
  bool grounded = false;
  String modeCheck = '';
  Json? lab;
  Json? assignment;
  Json? trial;
  List experiments = [];
  int tab = 0;
  int timeView = 0;
  bool busy = false, recording = false;
  String reply = '', feedback = '', warning = '', photoError = '';
  Json get policy => asJson(d['policy']);
  bool get examSubmitted =>
      isExamLocked(d) && (assignment?['submitted_at'] ?? d['submitted_at']) != null;
  String get listNetlist => (d['netlist'] ?? '').toString();
  Json get simulation => asJson(d['simulation']);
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
    } on TimeoutException {
      notify(
        'The request timed out. Check that the computer is processing and try again.',
      );
    } on SocketException {
      notify(
        'Cannot reach the computer. Start ScopeSense and check the USB connection.',
      );
    } on http.ClientException {
      notify('Connection was interrupted. Check USB forwarding and retry.');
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
    final value = asJson(await api.request('labs'));
    experiments = value['items'] is List ? value['items'] as List : const [];
    lab = null;
    assignment = null;
  }

  Future<void> login() async {
    api.base = val('host').replaceAll(RegExp(r'/+$'), '');
    final uri = Uri.parse(api.base);
    if (!uri.hasScheme || uri.host.isEmpty) {
      throw Exception('Enter a full computer API address.');
    }
    if (uri.scheme != 'https' &&
        !['localhost', '127.0.0.1', '10.0.2.2'].contains(uri.host)) {
      throw Exception('Use HTTPS for remote servers.');
    }
    if (val('user').isEmpty || val('pass').isEmpty) {
      throw Exception('Enter your username and password.');
    }
    final a = asJson(
      await api.request(
        'login',
        json: {'username': val('user'), 'password': val('pass')},
      ),
    );
    if (a['staff'] == true) {
      throw Exception('Use the instructor workspace in your computer browser.');
    }
    api.token = '${a['token'] ?? ''}';
    if (api.token.isEmpty) {
      throw Exception('Login response did not include a token.');
    }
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
    toleranceRun = null;
    photoSettings = {};
    transferInput = 'yellow';
    transferOutput = 'cyan';
    modeCheck = '';
    timeView = 0;
    if (!keepTab) tab = 0;
    photo = null;
    trial = null;
    circuitNote = '';
    feedback = '';
    reply = '';
    warning = '';
    photoError = '';
  }

  Future<void> open(int id) async {
    final value = asJson(await api.request('labs/$id'));
    inputs.remove('overall_notes')?.dispose();
    assignment = null;
    lab = value;
    _resetSectionState();
  }

  Future<void> openAssignment(int id, [int? sectionId]) async {
    final path = sectionId == null
        ? 'assignments/$id'
        : 'assignments/$id/section/$sectionId';
    final value = asJson(await api.request(path));
    final switching = assignment != null && assignment!['id'] == id;
    assignment = value;
    lab = asJson(value['active_section']);
    if (!switching) {
      inputs.remove('overall_notes')?.dispose();
      controller('overall_notes', value['notes'] ?? '');
    }
    final previousTab = tab;
    _resetSectionState(keepTab: switching);
    if (switching) {
      tab = previousTab.clamp(0, 5);
    }
  }

  Widget input(
    String key,
    String label, {
    dynamic initial,
    int lines = 1,
    bool secret = false,
    bool enabled = true,
    TextInputType? keyboardType,
  }) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 8),
    child: TextField(
      controller: controller(key, initial),
      obscureText: secret,
      enabled: enabled,
      keyboardType: keyboardType,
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
    bool enabled = true,
  }) => Padding(
    padding: const EdgeInsets.only(top: 6, bottom: 4, right: 5),
    child: outline
        ? OutlinedButton(
            onPressed: enabled ? () => run(action) : null,
            child: Text(text),
          )
        : FilledButton(
            onPressed: enabled ? () => run(action) : null,
            child: Text(text),
          ),
  );
  Widget miniButton(
    String text,
    VoidCallback action, {
    bool outline = true,
    bool enabled = true,
  }) => Padding(
    padding: const EdgeInsets.only(top: 6, bottom: 4, right: 5),
    child: outline
        ? OutlinedButton(
            onPressed: enabled ? action : null,
            child: Text(text),
          )
        : FilledButton(
            onPressed: enabled ? action : null,
            child: Text(text),
          ),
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
  Widget chart(
    List ref,
    List data, {
    bool log = false,
    bool phase = false,
    String? title,
    String? legend,
    double xScale = 1000.0,
  }) {
    double xValue(dynamic raw) {
      final n = (raw as num).toDouble();
      return log ? math.log(n) / math.ln10 : n * xScale;
    }

    LineChartBarData series(List values, Color color) => LineChartBarData(
      spots: [
        for (final pair in values)
          FlSpot(xValue(pair[0]), (pair[1] as num).toDouble()),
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
            title ??
                (phase
                    ? 'Phase · degrees vs log₁₀(Hz)'
                    : log
                    ? 'AC gain · dB vs log₁₀(Hz)'
                    : 'Output · V vs ms'),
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
            legend ??
                (data.isEmpty
                    ? 'Teal · ngspice'
                    : 'Teal · ngspice     Orange · comparison'),
            style: const TextStyle(fontSize: 12, color: Colors.white70),
          ),
        ],
      ),
    );
  }

  Widget metricTiles(Json metrics) {
    if (metrics.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 8, bottom: 6),
      child: Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          for (final entry in metrics.entries)
            Container(
              width: 124,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: const Color(0xfff3f8f9),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xffdbe7eb)),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    entry.key.toUpperCase(),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11,
                      color: Colors.blueGrey.shade700,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    '${numText(entry.value)} ${units[entry.key] ?? ''}'.trim(),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                      color: navy,
                    ),
                  ),
                  if (metricNote(entry.key, metrics).isNotEmpty)
                    Text(
                      metricNote(entry.key, metrics),
                      style: TextStyle(
                        fontSize: 10,
                        color: Colors.orange.shade900,
                      ),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  Widget qualityBadge(Json capture) {
    final quality = capture['quality'];
    if (quality == null) return const SizedBox.shrink();
    final confidence = capture['confidence'];
    final pct = confidence is num ? (confidence * 100).round() : null;
    final color = quality == 'High'
        ? teal
        : quality == 'Medium'
        ? Colors.orange.shade800
        : Colors.red.shade800;
    return Container(
      margin: const EdgeInsets.only(top: 6, bottom: 4),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.10),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: color.withValues(alpha: 0.35)),
      ),
      child: Text(
        '$quality confidence${pct == null ? '' : ' ($pct%)'}',
        style: TextStyle(color: color, fontWeight: FontWeight.w700, fontSize: 12),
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
    if (experiments.isEmpty)
      card([
        const Text('No published labs yet.'),
        const SizedBox(height: 8),
        const Text(
          'Ask your instructor to publish the lab, or check that the app is connected to the right computer.',
          style: TextStyle(color: Colors.blueGrey),
        ),
        button('Refresh', refresh, outline: true),
      ]),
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
  Widget examBanner() {
    final lines = examPolicySummary(d, submitted: examSubmitted);
    if (lines.isEmpty) return const SizedBox.shrink();
    return card([
      Text(
        'Exam mode active',
        style: TextStyle(
          color: Colors.orange.shade900,
          fontWeight: FontWeight.w700,
        ),
      ),
      const SizedBox(height: 4),
      for (final line in lines)
        Padding(
          padding: const EdgeInsets.only(top: 2),
          child: Text(
            '• $line',
            style: TextStyle(
              color: Colors.orange.shade900,
              fontWeight: FontWeight.w500,
            ),
          ),
        ),
    ]);
  }

  void syncSectionProgress() {
    if (assignment == null) return;
    final sections = assignment!['sections'];
    if (sections is! List) return;
    final values = asJson(d['values']);
    final done = values.length;
    for (final raw in sections) {
      if (raw is! Map) continue;
      if (raw['id'] == assignment!['active_section_id']) {
        final count = raw['count'] is num ? (raw['count'] as num).toInt() : 0;
        raw['done'] = done;
        raw['completed'] = count > 0 && done >= count;
        if (d['analysis'] is Map && d['analysis']['label'] != null) {
          raw['fault'] = d['analysis']['label'];
        }
      }
    }
  }

  List<Widget> measurements() {
    final hide = isExpectedHidden(d);
    final readings = d['readings'] is List ? d['readings'] as List : const [];
    final values = asJson(d['values']);
    final history = d['history'] is List ? d['history'] as List : const [];
    return [
      examBanner(),
      if (!hide && simulation['wave'] != null)
        chart(simulation['wave'], asJson(d['analysis'])['wave'] ?? []),
      for (int i = 0; i < readings.length; i++)
        measurement(i, asJson(readings[i]), asJson(values['$i'])),
      card([
        heading('Recent attempts'),
        if (history.isEmpty)
          const Text('No readings yet.', style: TextStyle(color: Colors.blueGrey))
        else
          for (final raw in history.take(20))
            if (raw is Map)
              Padding(
                padding: const EdgeInsets.only(bottom: 2),
                child: Text(
                  "${readingLabel(asJson(readings[raw['idx']]))} · ${numText(raw['value'])} · ${raw['status']}",
                ),
              ),
      ]),
    ];
  }

  Widget measurement(int i, Json f, Json? m) {
    final key = f['metric'];
    final hide = isExpectedHidden(d);
    final initial = m?['value'];
    return card([
      heading(readingLabel(f)),
      if (!hide)
        Text(
          "Expected ${numText(f['expected'] ?? simulation[key])} ${units[key] ?? ''}  ·  ${readingTolerance(f)}",
        ),
      input(
        'v$i',
        'Reading (${units[key] ?? ''})',
        initial: initial,
        enabled: !examSubmitted,
        keyboardType: const TextInputType.numberWithOptions(
          decimal: true,
          signed: true,
        ),
      ),
      button(
        'Check reading',
        () async {
          final r = asJson(
            await act('measure', {'idx': i, 'value': val('v$i')}),
          );
          d['values'] = asJson(d['values']);
          d['values']['$i'] = r;
          final history = d['history'] is List ? d['history'] as List : [];
          history.insert(0, {'idx': i, ...r});
          d['history'] = history;
          syncSectionProgress();
        },
        enabled: !examSubmitted,
      ),
      if (m != null) ...[
        Text(
          m['status'] == 'recorded'
              ? 'Recorded${m['attempts'] != null ? ' · attempt ${m['attempts']}' : ''}'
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
        for (final tip in (m['advice'] is List ? m['advice'] as List : const []))
          Text('• $tip'),
      ],
    ]);
  }

  List<Widget> prelab() {
    final cfg = asJson(d['config']);
    final steps = cfg['steps'] is List ? cfg['steps'] as List : const [];
    final discussion = cfg['discussion'] is List
        ? cfg['discussion'] as List
        : const [];
    final questions = d['questions'] is List ? d['questions'] as List : const [];
    final progress = asJson(d['progress']);
    return [
      examBanner(),
      if (steps.isNotEmpty)
        card([
          heading('Lab procedure'),
          for (int i = 0; i < steps.length; i++)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text('${i + 1}. ${stepText(steps[i])}'),
            ),
        ]),
      if (discussion.isNotEmpty)
        card([
          heading('Discussion · ungraded'),
          for (final item in discussion)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text('• $item'),
            ),
        ]),
      for (int i = 0; i < questions.length; i++)
        question(i, asJson(questions[i]), asJson(progress['$i'])),
      card([heading('Handout'), Text('${d['source'] ?? ''}')]),
    ];
  }

  Widget question(int i, Json q, Json? p) {
    final locked = isExamLocked(d);
    final aiOff = locked && policy['ai_mode'] == 'disabled';
    final maxH = locked
        ? math.min((policy['max_hints'] ?? 1) as int, 2)
        : 3;
    final level = (p?['level'] ?? 0) as int;
    final canHint =
        !examSubmitted &&
        !aiOff &&
        maxH > 0 &&
        (locked
            ? level < maxH
            : (p != null && p['correct'] != true && level < 3 && p['value'] != null));
    final labels = locked
        ? ['Conceptual hint', 'Conceptual hint', 'Conceptual hint']
        : ['Concept hint', 'Method hint', 'Solution'];
    return card([
      heading((q['text'] ?? '').toString()),
      input(
        'q$i',
        "Answer (${q['unit'] ?? ''})",
        initial: p?['value'],
        enabled: !examSubmitted,
      ),
      button(
        'Check answer',
        () async {
          d['progress'] = asJson(d['progress']);
          d['progress']['$i'] = await act('answer', {
            'idx': i,
            'value': val('q$i'),
          });
        },
        enabled: !examSubmitted,
      ),
      if (p != null) ...[
        Text(
          locked
              ? (p['submitted'] == true
                    ? 'Recorded${p['attempts'] != null ? ' · attempt ${p['attempts']}' : ''}'
                    : '')
              : (p['correct'] == true ? 'Correct' : 'Try again'),
        ),
        for (final tip in (p['help'] is List ? p['help'] as List : const []))
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text('$tip'),
          ),
      ],
      if (canHint)
        button(
          locked ? 'Conceptual hint ($level/$maxH)' : labels[level],
          () async {
            d['progress'] = asJson(d['progress']);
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
    transferInput = 'yellow';
    transferOutput = 'cyan';
    photoError = '';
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
    try {
      final m = asJson(await act('read', {}, photo));
      photoSettings = m;
      for (final k in ['vdiv', 'vdiv2', 'vpp', 'vpp2']) {
        controller('pair_$k').text = m[k]?.toString() ?? '';
      }
      controller('dx').text = (m['divx'] ?? 10).toString();
      controller('dy').text = (m['divy'] ?? 8).toString();
      for (final k in screenFields) {
        controller(k).text = m[k]?.toString() ?? '';
      }
    } catch (e) {
      photoError =
          'Automatic readout failed. Enter the scales and readings manually.';
      rethrow;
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

  Widget colorSwatch(String color) {
    final swatch = switch (color) {
      'yellow' => const Color(0xffffd633),
      'cyan' => const Color(0xff22d3ee),
      'green' => const Color(0xff34f564),
      'magenta' => const Color(0xfff542e6),
      _ => Colors.grey,
    };
    return CircleAvatar(radius: 6, backgroundColor: swatch);
  }

  Widget traceColorChip(String color, bool selected, VoidCallback onTap) =>
      ChoiceChip(
        avatar: colorSwatch(color),
        label: Text(color),
        selected: selected,
        onSelected: (_) => onTap(),
      );

  void setTransferColor({required bool input, required String color}) {
    setState(() {
      if (input) {
        if (transferOutput == color) transferOutput = transferInput;
        transferInput = color;
      } else {
        if (transferInput == color) transferInput = transferOutput;
        transferOutput = color;
      }
      transferResult = null;
    });
  }

  void swapTransferChannels() {
    final oldInput = transferInput;
    final oldOutput = transferOutput;
    final v1 = val('pair_vdiv');
    final v2 = val('pair_vdiv2');
    final p1 = val('pair_vpp');
    final p2 = val('pair_vpp2');
    setState(() {
      transferInput = oldOutput;
      transferOutput = oldInput;
      controller('pair_vdiv').text = v2;
      controller('pair_vdiv2').text = v1;
      controller('pair_vpp').text = p2;
      controller('pair_vpp2').text = p1;
      transferResult = null;
    });
  }

  Future<void> compareChannels() async {
    transferResult = null;
    final opts = pairOptions(
      {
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
      },
      false,
      input: transferInput,
      output: transferOutput,
    );
    transferResult = asJson(
      await act('transfer', {'options': jsonEncode(opts)}, photo),
    );
  }

  Future<void> confirm(bool trace) async {
    final opts = {
      for (final k in screenFields)
        if (val(k) != '') k: double.parse(val(k).replaceAll(',', '.')),
    };
    final a = asJson(
      trace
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
          : await act('confirm', opts),
    );
    warning = a['warning'] ?? '';
    if (warning.isEmpty) {
      d['analysis'] = a;
      photo = null;
      photoError = '';
      syncSectionProgress();
    }
  }

  List<Widget> scope() {
    final a = asJson(d['analysis']);
    final hide = isExpectedHidden(d);
    final locked = isExamLocked(d);
    final captureOnly = locked && policy['allow_photo_metrics'] != true;
    final captureInfo = asJson(a['capture']);
    final metrics = asJson(a['metrics']);
    final advice = a['advice'] is List ? a['advice'] as List : const [];
    final simWave = simulation['wave'];
    final analysisWave = a['wave'] is List ? a['wave'] as List : const [];
    final showComparison = !locked && a['label'] != null;
    final captureSuggestions = captureInfo['suggestions'] is List
        ? captureInfo['suggestions'] as List
        : const [];
    final pair = transferResult == null ? null : asJson(transferResult);
    return [
      if (warning.isNotEmpty)
        card([
          Text(
            warning,
            style: TextStyle(
              color: Colors.red.shade800,
              fontWeight: FontWeight.w600,
            ),
          ),
        ]),
      if (!hide && simWave != null) chart(simWave as List, analysisWave),
      card([
        heading('Capture a trace'),
        Text(
          captureOnly
              ? 'Exam capture-only mode: take a photo as evidence and record your own instrument readings manually.'
              : 'Frame the grid and the channel settings. Keep the sensor parallel to the display.',
        ),
        Wrap(
          children: [
            button(
              'Camera',
              () async => capture(ImageSource.camera),
              enabled: !examSubmitted,
            ),
            button(
              'Gallery',
              () async => capture(ImageSource.gallery),
              outline: true,
              enabled: !examSubmitted,
            ),
            button('CSV', () async {
              final files = await FilePicker.pickFiles(
                type: FileType.custom,
                allowedExtensions: ['csv'],
              );
              if (files.isNotEmpty && files.first.path != null) {
                final r = asJson(
                  await act('csv', {}, File(files.first.path!)),
                );
                warning = r['warning'] ?? '';
                if (warning.isEmpty) {
                  d['analysis'] = r;
                  photo = null;
                  photoError = '';
                  syncSectionProgress();
                }
              }
            }, outline: true, enabled: !examSubmitted),
          ],
        ),
        if (photo != null) ...[
          ConstrainedBox(
            constraints: const BoxConstraints(maxHeight: 240),
            child: Image.file(photo!, fit: BoxFit.contain),
          ),
          if (photoSettings['preview'] != null) ...[
            const SizedBox(height: 8),
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 240),
              child: Image.memory(
                base64Decode(photoSettings['preview']),
                fit: BoxFit.contain,
              ),
            ),
          ],
          if (photoError.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                photoError,
                style: TextStyle(color: Colors.orange.shade900),
              ),
            ),
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              photoSettings['message'] ??
                  'Review the instrument readings before saving.',
            ),
          ),
          Wrap(
            children: [
              for (final color in traceColors)
                traceColorChip(
                  color,
                  val('color') == color,
                  () {
                    if (examSubmitted) return;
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
          for (final k in screenFields)
            input(
              k,
              '$k (${units[k] ?? ''})',
              enabled: !examSubmitted,
            ),
          button(
            'Confirm readings',
            () async => confirm(false),
            enabled: !examSubmitted,
          ),
          if (!captureOnly) ...[
            CheckboxListTile(
              value: grounded,
              onChanged: examSubmitted
                  ? null
                  : (v) => setState(() => grounded = v ?? false),
              contentPadding: EdgeInsets.zero,
              title: const Text('Zero line verified for DC and RMS'),
              subtitle: const Text(
                'Required before DC offset and RMS are trusted.',
              ),
            ),
            input(
              'crop',
              'Optional original crop % (left, top, right, bottom)',
              enabled: !examSubmitted,
            ),
            input(
              'dx',
              'Horizontal divisions',
              initial: 10,
              enabled: !examSubmitted,
            ),
            input(
              'dy',
              'Vertical divisions',
              initial: 8,
              enabled: !examSubmitted,
            ),
            input(
              'zero',
              'Zero line from top (%)',
              initial: 50,
              enabled: !examSubmitted,
            ),
            button(
              'Extract waveform',
              () async => confirm(true),
              outline: true,
              enabled: !examSubmitted,
            ),
            ExpansionTile(
              title: const Text('Two-channel gain and phase'),
              children: [
                const Text(
                  'Check seconds per division and crop above. Choose any two distinct trace colours; both channels must share a timebase. This preview is temporary.',
                ),
                const SizedBox(height: 8),
                const Text('Input trace colour'),
                Wrap(
                  children: [
                    for (final color in traceColors)
                      traceColorChip(
                        color,
                        transferInput == color,
                        () => setTransferColor(input: true, color: color),
                      ),
                  ],
                ),
                const SizedBox(height: 4),
                const Text('Output trace colour'),
                Wrap(
                  children: [
                    for (final color in traceColors)
                      traceColorChip(
                        color,
                        transferOutput == color,
                        () => setTransferColor(input: false, color: color),
                      ),
                  ],
                ),
                input(
                  'pair_vdiv',
                  'Input V/div ($transferInput)',
                  enabled: !examSubmitted,
                ),
                input(
                  'pair_vdiv2',
                  'Output V/div ($transferOutput)',
                  enabled: !examSubmitted,
                ),
                input(
                  'pair_vpp',
                  'Input Vpp optional ($transferInput)',
                  enabled: !examSubmitted,
                ),
                input(
                  'pair_vpp2',
                  'Output Vpp optional ($transferOutput)',
                  enabled: !examSubmitted,
                ),
                Wrap(
                  children: [
                    miniButton(
                      'Swap input/output',
                      swapTransferChannels,
                      enabled: !examSubmitted,
                    ),
                    button(
                      'Measure transfer',
                      compareChannels,
                      enabled: !examSubmitted,
                    ),
                  ],
                ),
                if (pair != null) ...[
                  Text(
                    "${numText(pair['gain'])} dB · ${numText(pair['phase'])}° · ${numText(pair['frequency'])} Hz",
                    style: const TextStyle(
                      fontWeight: FontWeight.w700,
                      color: navy,
                    ),
                  ),
                  Text(
                    "$transferInput input ${numText(pair['input_vpp'])} Vpp → $transferOutput output ${numText(pair['output_vpp'])} Vpp · Confidence ${((pair['confidence'] is num ? pair['confidence'] as num : 0) * 100).round()}%",
                  ),
                  if (pair['warning'] != null &&
                      '${pair['warning']}'.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 6),
                      child: Text(
                        '${pair['warning']}',
                        style: TextStyle(color: Colors.orange.shade900),
                      ),
                    ),
                  if (pair['suggestions'] is List)
                    for (final tip in pair['suggestions'] as List)
                      Padding(
                        padding: const EdgeInsets.only(top: 2),
                        child: Text(
                          '• $tip',
                          style: TextStyle(color: Colors.orange.shade900),
                        ),
                      ),
                  const Text('Mean removed · teal output and orange input'),
                  chart(
                    [
                      for (final p in (pair['samples'] is List
                          ? pair['samples'] as List
                          : const []))
                        [p[0], p[2]],
                    ],
                    [
                      for (final p in (pair['samples'] is List
                          ? pair['samples'] as List
                          : const []))
                        [p[0], p[1]],
                    ],
                    title: 'Aligned traces · V vs ms',
                    legend: 'Teal · output     Orange · input',
                  ),
                ],
              ],
            ),
          ],
        ],
      ]),
      if (a['capture_only'] == true)
        card([
          heading('Capture recorded'),
          Text(
            'Automatic trace metrics and reference comparison are hidden in Exam mode (${a['origin'] ?? 'capture'}).',
          ),
        ]),
      if (showComparison)
        card([
          Text(
            '${a['origin'] ?? 'Preview'} · Signal check',
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: teal,
            ),
          ),
          const SizedBox(height: 4),
          heading('${a['label']}'),
          if (captureInfo.isNotEmpty) ...[
            Text(
              "${captureInfo['style'] ?? ''} · ${captureInfo['channel'] ?? ''} · ${(((captureInfo['coverage'] is num ? captureInfo['coverage'] as num : 0) * 100).round())}% of columns observed",
            ),
            qualityBadge(captureInfo),
            if (captureSuggestions.isNotEmpty)
              Container(
                margin: const EdgeInsets.only(top: 6),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.orange.shade50,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (final tip in captureSuggestions)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 2),
                        child: Text(
                          '• $tip',
                          style: TextStyle(color: Colors.orange.shade900),
                        ),
                      ),
                  ],
                ),
              ),
          ],
          metricTiles(metrics),
          for (final tip in advice) Text('• $tip'),
          const SizedBox(height: 4),
          const Text(
            'Phase is referenced to the start of the capture. THD uses up to 10 harmonics. Noise is residual RMS.',
            style: TextStyle(fontSize: 12, color: Colors.blueGrey),
          ),
          if (a['grid'] != null)
            Text('Estimated horizontal divisions: ${a['grid']}'),
          if (a['model'] is Map)
            Text(
              "Synthetic CNN: ${a['model']['label']} · ${((a['model']['confidence'] is num ? a['model']['confidence'] as num : 0) * 100).round()}% confidence",
            ),
        ])
      else if (metrics.isNotEmpty)
        card([
          Text(
            '${a['origin'] ?? 'capture'} · Recorded',
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: teal,
            ),
          ),
          const SizedBox(height: 4),
          heading('Capture recorded'),
          metricTiles(metrics),
          if (captureInfo.isNotEmpty) ...[
            Text(
              "${captureInfo['style'] ?? ''} · ${captureInfo['channel'] ?? ''} · ${(((captureInfo['coverage'] is num ? captureInfo['coverage'] as num : 0) * 100).round())}% of columns observed",
            ),
            qualityBadge(captureInfo),
            if (captureSuggestions.isNotEmpty)
              for (final tip in captureSuggestions)
                Padding(
                  padding: const EdgeInsets.only(top: 2),
                  child: Text(
                    '• $tip',
                    style: TextStyle(color: Colors.orange.shade900),
                  ),
                ),
          ],
        ]),
    ];
  }

  Future<void> export(String ext) async {
    if (ext == 'pdf' && !examSubmitted) {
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
      result = asJson(await act('rebuild', {}, File(file.path)));
    } else {
      final files = await FilePicker.pickFiles();
      if (files.isEmpty || files.first.path == null) return;
      final file = File(files.first.path!);
      result = asJson(
        await act(
          isCircuitFile(file.path) ? 'uploadasc' : 'rebuild',
          {},
          file,
        ),
      );
    }
    controller('net').text = result['netlist'] ?? '';
    circuitNote = (result['warnings'] is List
            ? result['warnings'] as List
            : const [])
        .join('\n');
    trial = result['simulation'] is Map ? asJson(result['simulation']) : null;
  }

  Future<void> loadDiagram() async {
    diagram = await act('diagram', {}, null, true) as Uint8List;
  }

  void showSchematicDialog() {
    if (diagram == null) return;
    showDialog<void>(
      context: context,
      builder: (ctx) {
        final size = MediaQuery.sizeOf(ctx);
        return Dialog(
          insetPadding: const EdgeInsets.all(8),
          backgroundColor: Colors.white,
          child: SizedBox(
            width: double.maxFinite,
            height: size.height * 0.82,
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 8, 4, 4),
                  child: Row(
                    children: [
                      const Expanded(
                        child: Text(
                          'Schematic · pinch to zoom',
                          style: TextStyle(
                            fontWeight: FontWeight.w700,
                            color: navy,
                          ),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      IconButton(
                        icon: const Icon(Icons.close),
                        onPressed: () => Navigator.of(ctx).pop(),
                      ),
                    ],
                  ),
                ),
                Expanded(
                  child: Container(
                    color: Colors.white,
                    margin: const EdgeInsets.all(6),
                    child: InteractiveViewer(
                      minScale: 0.8,
                      maxScale: 10,
                      boundaryMargin: const EdgeInsets.all(160),
                      child: Center(
                        child: Image.memory(
                          diagram!,
                          fit: BoxFit.contain,
                          filterQuality: FilterQuality.high,
                          gaplessPlayback: true,
                        ),
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  List<Widget> schematicWidgets() {
    if (diagram == null) {
      return [button('Show schematic', loadDiagram)];
    }
    return [
      Wrap(
        children: [
          miniButton('Enlarge schematic', showSchematicDialog),
          button('Reload schematic', loadDiagram, outline: true),
        ],
      ),
      const Text(
        'Pinch to zoom; tap Enlarge schematic for a full-screen readable view.',
        style: TextStyle(fontSize: 12, color: Colors.blueGrey),
      ),
      const SizedBox(height: 6),
      ClipRRect(
        borderRadius: BorderRadius.circular(12),
        child: Container(
          height: 320,
          width: double.infinity,
          color: Colors.white,
          child: InteractiveViewer(
            minScale: 0.8,
            maxScale: 8,
            boundaryMargin: const EdgeInsets.all(100),
            child: Image.memory(
              diagram!,
              fit: BoxFit.contain,
              filterQuality: FilterQuality.high,
              gaplessPlayback: true,
            ),
          ),
        ),
      ),
      const SizedBox(height: 6),
      const Text(
        'Matching node labels are connected. Node 0 is ground.',
        style: TextStyle(fontSize: 12, color: Colors.blueGrey),
      ),
    ];
  }

  Widget eeTile(Json dev) {
    final region = '${dev['region'] ?? 'Unknown'}';
    final color = switch (region.toLowerCase()) {
      'active' => teal,
      'saturation' => Colors.deepPurple.shade700,
      'cutoff' => Colors.blueGrey.shade700,
      _ => Colors.red.shade800,
    };
    final bias = dev['vbe'] != null
        ? 'Vbe ${numText(dev['vbe'])} V · Vce ${numText(dev['vce'])} V'
        : 'Vgs ${numText(dev['vgs'])} V · Vds ${numText(dev['vds'])} V';
    return Container(
      width: 146,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: const Color(0xfff3f8f9),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xffdbe7eb)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${dev['name'] ?? 'Q'} ${dev['model'] != null ? '(${dev['model']})' : ''}',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontWeight: FontWeight.w700,
              color: navy,
              fontSize: 13,
            ),
          ),
          const SizedBox(height: 6),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            decoration: BoxDecoration(
              color: color.withValues(alpha: 0.12),
              borderRadius: BorderRadius.circular(20),
            ),
            child: Text(
              region,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                color: color,
                fontWeight: FontWeight.w700,
                fontSize: 12,
              ),
            ),
          ),
          const SizedBox(height: 6),
          Text(
            bias,
            style: const TextStyle(fontSize: 11, color: Colors.blueGrey),
          ),
        ],
      ),
    );
  }

  Widget? eeOperatingCard(Json sim) {
    final ee = asJson(sim['ee']);
    final devices = ee['devices'] is List
        ? ee['devices'] as List
        : const [];
    final notes = ee['notes'] is List ? ee['notes'] as List : const [];
    if (devices.isEmpty && notes.isEmpty) return null;
    return card([
      heading('EE operating regions'),
      if (devices.isNotEmpty)
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final raw in devices)
              if (raw is Map) eeTile(asJson(raw)),
          ],
        ),
      if (notes.isNotEmpty) ...[
        const SizedBox(height: 8),
        Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: Colors.orange.shade50,
            borderRadius: BorderRadius.circular(10),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final note in notes)
                Padding(
                  padding: const EdgeInsets.only(bottom: 2),
                  child: Text(
                    '• $note',
                    style: TextStyle(color: Colors.orange.shade900),
                  ),
                ),
            ],
          ),
        ),
      ],
    ]);
  }

  List<Widget> circuit() {
    final locked = isExamLocked(d);
    final canExplore = !locked || policy['allow_exploration'] == true;
    final sim = simulation;
    final eeCard = eeOperatingCard(sim);
    final bode = d['bode'] is List ? d['bode'] as List : const [];
    if (!canExplore) {
      return [
        card([
          heading('Circuit under test'),
          if ((d['course'] ?? '').isNotEmpty) Text('${d['source'] ?? ''}'),
          ...schematicWidgets(),
          const SizedBox(height: 8),
          const Text(
            'Simulator exploration tools and reference Bode curves are disabled during Exam mode.',
          ),
        ]),
        ?eeCard,
        card([
          heading('Bode measurement'),
          input('hz', 'Frequency (Hz)', initial: 1000),
          input('gain', 'Gain (dB)'),
          button(
            'Add point',
            () async {
              d['bode'] = await act('bode', {
                'frequency': val('hz'),
                'gain': val('gain'),
              });
            },
            enabled: !examSubmitted,
          ),
          for (final pt in bode)
            if (pt is List && pt.length >= 2)
              Text("${pt[0]} Hz  ·  ${pt[1]} dB"),
        ]),
      ];
    }
    final nodes = asJson(sim['nodes']);
    final band = asJson(sim['band']);
    final wave = sim['wave'] is List ? sim['wave'] as List : const [];
    final drive = sim['drive'] is List ? sim['drive'] as List : const [];
    final ac = sim['ac'] is List ? sim['ac'] as List : const [];
    final defaults = circuitDefaults(listNetlist);
    final xy = <List<dynamic>>[
      if (drive.isNotEmpty && wave.isNotEmpty)
        for (int i = 0; i < wave.length && i < drive.length; i++)
          if (wave[i] is List && drive[i] is List)
            [drive[i][1], wave[i][1]],
    ];
    return [
      card([
        heading('Circuit under test'),
        if ((d['course'] ?? '').isNotEmpty) Text('${d['source'] ?? ''}'),
        ...schematicWidgets(),
        if (nodes.isNotEmpty) ...[
          const SizedBox(height: 8),
          heading('DC operating point'),
          Wrap(
            spacing: 12,
            runSpacing: 6,
            children: [
              for (final entry in nodes.entries)
                Text("${entry.key}  ${numText(entry.value)} V"),
            ],
          ),
        ],
        if (band.isNotEmpty)
          Text(
            "−3 dB crossings · ${numText(band['low_hz'])} / ${numText(band['high_hz'])} Hz",
          ),
        if (listNetlist.contains('VCM '))
          button('Compare common mode', () async {
            final r = asJson(
              await act('sweep', {'name': '', 'mode': 'common'}),
            );
            modeCheck =
                "Differential ${numText(r['diff'])} dB · Common ${numText(r['common'])} dB · CMRR ${numText(r['cmrr'])} dB";
          }),
        if (modeCheck.isNotEmpty) Text(modeCheck),
      ]),
      ?eeCard,
      if (drive.isNotEmpty && wave.isNotEmpty) ...[
        Wrap(
          spacing: 8,
          children: [
            ChoiceChip(
              label: const Text('Time'),
              selected: timeView == 0,
              onSelected: (_) => setState(() => timeView = 0),
            ),
            ChoiceChip(
              label: const Text('X–Y transfer'),
              selected: timeView == 1,
              onSelected: (_) => setState(() => timeView = 1),
            ),
          ],
        ),
        const SizedBox(height: 6),
        if (timeView == 0)
          chart(wave, drive, legend: 'Teal · output     Orange · input')
        else
          chart(
            xy,
            [],
            title: 'Output · V vs input · V',
            legend: 'Teal · Vout vs Vin',
            xScale: 1.0,
          ),
      ],
      card([
        heading('Component sweep'),
        const Text(
          'Change one component on a temporary copy of the approved netlist. Tap a value to preview its effect.',
        ),
        input('sweepName', 'Component', initial: defaults[0]),
        input('sweepValues', 'Values separated by commas'),
        button('Run sweep', () async {
          sweepRows = [];
          final rows = await act('sweep', {
            'name': val('sweepName'),
            'values': sweepValues(val('sweepValues')),
          });
          sweepRows = rows is List ? rows : const [];
          if (sweepRows.isNotEmpty) trial = asJson(sweepRows.first);
          circuitNote = 'Component sweep · temporary simulation';
        }),
        for (final r in sweepRows)
          if (r is Map)
            TextButton(
              onPressed: () => setState(() {
                trial = asJson(r);
                circuitNote = "Sweep · ${r['value']}";
              }),
              child: Text(
                "${r['value']} · ${numText(r['vpp'])} Vpp · ${numText(r['gain'])} dB · ${numText(r['phase'])}°",
              ),
            ),
        if (trial?['wave'] is List &&
            sweepRows.any(
              (r) => r is Map && r['value'] == trial?['value'],
            ))
          chart(wave, trial!['wave'] as List),
      ]),
      card([
        heading('Monte Carlo analysis'),
        const Text(
          'Estimate component spread for the approved circuit. Each resistor and BJT forward beta varies independently within a uniform range.',
        ),
        input(
          'mcR',
          'Resistance ± %',
          initial: 5,
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
        ),
        input(
          'mcB',
          'BJT beta ± %',
          initial: 20,
          keyboardType: const TextInputType.numberWithOptions(decimal: true),
        ),
        input(
          'mcN',
          'Trials (4–64)',
          initial: 32,
          keyboardType: TextInputType.number,
        ),
        input(
          'mcSeed',
          'Random seed',
          initial: 471,
          keyboardType: TextInputType.number,
        ),
        button('Run tolerance study', () async {
          double num(String key) =>
              double.parse(val(key).trim().replaceAll(',', '.'));
          toleranceRun = asJson(
            await act('tolerances', {
              'resistors': num('mcR'),
              'beta': num('mcB'),
              'count': int.parse(val('mcN')),
              'seed': int.parse(val('mcSeed')),
            }),
          );
        }),
        if (toleranceRun != null) ...[
          Text(
            "${toleranceRun!['count']} trials · ${toleranceRun!['parts']} varied parts · seed ${toleranceRun!['seed']}",
            style: const TextStyle(fontWeight: FontWeight.w600, color: navy),
          ),
          for (final key in ['vpp', 'dc', 'gain'])
            if (asJson(toleranceRun!['metrics'])[key] is Map) ...[
              Builder(
                builder: (_) {
                  final m = asJson(asJson(toleranceRun!['metrics'])[key]);
                  final q = m['quantiles'] is List ? m['quantiles'] as List : const [];
                  return Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      "$key · nominal ${numText(sim[key])} ${units[key] ?? ''} · mean ${numText(m['mean'])} · SD ${numText(m['std'])}${q.length >= 3 ? ' · 5–95% ${numText(q[0])} to ${numText(q[2])}' : ''}",
                    ),
                  );
                },
              ),
            ],
        ],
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
        input('net', 'Working netlist', initial: listNetlist, lines: 5),
        Wrap(
          children: [
            button('Run ngspice', () async {
              final r = asJson(await act('drawing', {'netlist': val('net')}));
              trial = r['simulation'] is Map ? asJson(r['simulation']) : null;
              circuitNote =
                  'Temporary simulation. The approved circuit is unchanged.';
            }),
            button('Run LTspice', () async {
              trial = asJson(await act('ltspice', {'netlist': val('net')}));
              circuitNote =
                  "RMS difference from ngspice: ${numText(trial?['difference'])} V";
            }, outline: true),
          ],
        ),
        if (trial != null &&
            !sweepRows.any(
              (r) => r is Map && r['value'] == trial?['value'],
            ) &&
            trial!['wave'] is List)
          chart(wave, trial!['wave'] as List),
      ]),
      if (ac.isNotEmpty) ...[
        chart(ac, bode, log: true),
        chart(
          [
            for (final p in ac)
              if (p is List && p.length >= 3) [p[0], p[2]],
          ],
          [],
          log: true,
          phase: true,
        ),
      ],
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
        if (bode.isEmpty)
          const Text('No Bode points yet.', style: TextStyle(color: Colors.blueGrey))
        else
          for (final pt in bode)
            if (pt is List && pt.length >= 2)
              Text("${pt[0]} Hz  ·  ${pt[1]} dB"),
      ]),
      card([
        heading('What if…'),
        SelectableText(
          listNetlist,
          style: const TextStyle(fontFamily: 'monospace'),
        ),
        input('part', 'Component', initial: defaults[0]),
        input('new', 'New value', initial: defaults[1]),
        button('Simulate', () async {
          final r = await act('whatif', {
            'name': val('part'),
            'value': val('new'),
          });
          trial = asJson(r);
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
    final aiOff = locked && policy['ai_mode'] == 'disabled';
    if (aiOff) {
      return [
        examBanner(),
        card([
          heading('Lab assistant disabled'),
          const Text('Your instructor has disabled AI assistance for this exam.'),
        ]),
      ];
    }
    final maxHints = policy['max_hints'] ?? 1;
    return [
      examBanner(),
      card([
        heading(locked ? 'Exam conceptual hints' : 'Lab assistant'),
        Text(
          locked
              ? 'Exam mode: conceptual hints only (max $maxHints). Direct answers and what-if simulations are disabled.'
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
              final a = asJson(await act('ask', {'text': val('query')}));
              reply = "${a['answer'] ?? ''}\n\n${a['source'] ?? ''}";
              for (final quote in (a['citations'] is List
                  ? a['citations'] as List
                  : const [])) {
                if (quote is Map) {
                  reply += "\nPage ${quote['page']} · ${quote['quote']}";
                }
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
    final res = asJson(
      await api.request(
        'assignments/${assignment!['id']}/progress',
        json: {
          'active_section_id': assignment!['active_section_id'],
          'notes': val('overall_notes'),
          'submit': submit,
        },
      ),
    );
    assignment!['notes'] = res['notes'];
    assignment!['submitted_at'] = res['submitted_at'];
  }

  List<Widget> report() {
    final locked = isExamLocked(d);
    final aiOff = locked && policy['ai_mode'] == 'disabled';
    final submitted =
        assignment?['submitted_at'] ?? d['submitted_at'];
    final sections = assignment != null && assignment!['sections'] is List
        ? assignment!['sections'] as List
        : const [];
    return [
      if (assignment != null)
        card([
          heading('Full lab report (${sections.length} sections)'),
          for (int i = 0; i < sections.length; i++)
            Builder(
              builder: (_) {
                final row = asJson(sections[i]);
                final done = row['done'] ?? 0;
                final count = row['count'] ?? 0;
                final completed =
                    row['completed'] == true ||
                    (count is num && count > 0 && done is num && done >= count);
                final meta = [
                  if ('${row['figure'] ?? ''}'.isNotEmpty) '${row['figure']}',
                  if (row['source_page'] != null) 'p. ${row['source_page']}',
                  if (row['fault'] != null) '${row['fault']}',
                ].join(' · ');
                return Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              "${i + 1}. ${row['title']} · $done/$count readings${completed ? ' · Complete' : ''}",
                              style: const TextStyle(fontWeight: FontWeight.w600),
                            ),
                            if (meta.isNotEmpty)
                              Text(
                                meta,
                                style: const TextStyle(
                                  fontSize: 12,
                                  color: Colors.blueGrey,
                                ),
                              ),
                          ],
                        ),
                      ),
                      TextButton(
                        onPressed: busy || recording
                            ? null
                            : () => run(
                                () => openAssignment(
                                  assignment!['id'] as int,
                                  row['id'] as int,
                                ),
                              ),
                        child: const Text('Open'),
                      ),
                    ],
                  ),
                );
              },
            ),
          const SizedBox(height: 8),
          input(
            'overall_notes',
            'Overall lab discussion & interpretation',
            initial: assignment!['notes'] ?? '',
            lines: 5,
            enabled: !examSubmitted,
          ),
          Wrap(
            children: [
              button(
                'Save discussion',
                () async {
                  await saveAssignmentProgress();
                  notify('Discussion saved');
                },
                enabled: !examSubmitted,
              ),
              button(
                submitted != null ? 'Submitted' : 'Submit lab',
                () async {
                  await saveAssignmentProgress(submit: true);
                  notify('Lab submitted');
                },
                outline: true,
                enabled: submitted == null && !examSubmitted,
              ),
            ],
          ),
          if (submitted != null)
            Padding(
              padding: const EdgeInsets.only(top: 4, bottom: 4),
              child: Text(
                'Submitted · ${submitted.toString()}',
                style: const TextStyle(
                  color: teal,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          button('Open full lab PDF', () async => export('pdf')),
        ]),
      if (assignment == null && locked)
        card([
          heading('Exam submission'),
          Text(
            d['submitted_at'] != null
                ? 'This exam was submitted · ${d['submitted_at']}.'
                : 'Submit when all readings and answers are recorded. Submitting locks further edits.',
          ),
          button(
            d['submitted_at'] != null ? 'Exam submitted' : 'Submit exam',
            () async {
              final r = asJson(await act('submit', {}));
              d['submitted_at'] = r['submitted_at'];
              notify('Exam submitted.');
            },
            enabled: d['submitted_at'] == null,
          ),
        ]),
      examBanner(),
      card([
        heading(
          assignment != null ? 'Current section notes' : 'Lab report draft',
        ),
        Text(
          locked
              ? 'Your interpretation is stored with the exam submission. Expected values stay hidden until release.'
              : 'Tables, available traces and errors are included. Write your own interpretation below.',
        ),
        input(
          'notes',
          'Your interpretation',
          initial: d['notes'],
          lines: 6,
          enabled: !examSubmitted,
        ),
        Wrap(
          children: [
            button(
              'Save',
              () async {
                await saveNotes();
                notify('Notes saved');
              },
              enabled: !examSubmitted,
            ),
            if (!aiOff)
              button(
                'Feedback',
                () async {
                  d['notes'] = val('notes');
                  feedback = asJson(
                    await act('feedback', {'text': d['notes']}),
                  )['answer'];
                },
                outline: true,
                enabled: !examSubmitted,
              ),
          ],
        ),
        if (feedback.isNotEmpty) Text(feedback),
        if (assignment == null)
          button('Open PDF draft', () async => export('pdf')),
      ]),
    ];
  }

  Widget assignmentHeader() {
    final a = assignment!;
    final sections = a['sections'] is List ? a['sections'] as List : const [];
    final rows = [
      for (final raw in sections)
        if (raw is Map) asJson(raw),
    ];
    final totals = assignmentTotals(a);
    final done = (totals['done'] as int?) ?? 0;
    final count = math.max(1, (totals['count'] as int?) ?? 0);
    final doneSections = (totals['done_sections'] as int?) ?? 0;
    final activeId = a['active_section_id'];
    int activeIndex = rows.indexWhere((row) => row['id'] == activeId);
    if (activeIndex < 0 && rows.isNotEmpty) activeIndex = 0;
    final selectedId = rows.isNotEmpty ? rows[activeIndex]['id'] as int? : null;
    final active = rows.isNotEmpty ? rows[activeIndex] : <String, dynamic>{};
    final submitted = a['submitted_at'];
    final meta = [
      if (rows.isNotEmpty) 'Section ${activeIndex + 1} of ${rows.length}',
      if ('${active['figure'] ?? ''}'.isNotEmpty) '${active['figure']}',
      if (active['source_page'] != null) 'p. ${active['source_page']}',
    ].join(' · ');
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (rows.isNotEmpty)
            DropdownButtonFormField<int>(
              key: ValueKey('${a['id']}-$selectedId-${rows.length}'),
              initialValue: selectedId,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Lab section',
                contentPadding: EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              items: [
                for (int i = 0; i < rows.length; i++)
                  DropdownMenuItem<int>(
                    value: rows[i]['id'] as int,
                    child: Text(
                      "${i + 1}. ${rows[i]['title']} (${rows[i]['done'] ?? 0}/${rows[i]['count'] ?? 0})${rows[i]['completed'] == true ? ' ✓' : ''}",
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
              onChanged: busy || recording
                  ? null
                  : (secId) {
                      if (secId != null && secId != selectedId) {
                        run(
                          () => openAssignment(
                            a['id'] as int,
                            secId,
                          ),
                        );
                      }
                    },
            ),
          const SizedBox(height: 6),
          LinearProgressIndicator(
            value: (done / count).clamp(0.0, 1.0).toDouble(),
            color: teal,
          ),
          const SizedBox(height: 4),
          Text(
            "$doneSections/${rows.length} sections complete · $done/$count readings${submitted != null ? ' · Submitted' : ''}${meta.isNotEmpty ? ' · $meta' : ''}",
            style: const TextStyle(fontSize: 12, color: Colors.blueGrey),
          ),
        ],
      ),
    );
  }

  void logout() {
    if (recording) {
      recorder?.stop();
      recording = false;
    }
    setState(() {
      api.token = '';
      lab = null;
      assignment = null;
      experiments = [];
      inputs.remove('overall_notes')?.dispose();
      _resetSectionState();
    });
  }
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
                ? '${assignment != null ? assignment!['title'] : d['title']}'
                : 'ScopeSense',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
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
                onPressed: busy || recording ? null : logout,
              ),
          ],
        ),
        body: SafeArea(
          child: Column(
            children: [
              if (busy) const LinearProgressIndicator(),
              if (inLab && assignment != null) assignmentHeader(),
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
                    keyboardDismissBehavior:
                        ScrollViewKeyboardDismissBehavior.onDrag,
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
