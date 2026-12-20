import 'dart:ui' show Size;

import 'package:flutter_test/flutter_test.dart';
import 'package:scopesense/main.dart';

void main() {
  testWidgets('local login screen', (tester) async {
    await tester.pumpWidget(const ScopeSense());
    expect(find.text("Student workspace"), findsOneWidget);
    expect(find.text("Open workspace"), findsOneWidget);
    expect(find.text("http://127.0.0.1:8471"), findsOneWidget);
  });
  test('readings distinguish frequencies and absolute limits', () {
    final field = <String, dynamic>{
      'label': 'Gain',
      'metric': 'gain',
      'tolerance': 5,
      'absolute': 0.5,
      'frequency': 12800,
    };
    expect(readingLabel(field), 'Gain · 12800 Hz');
    expect(readingTolerance(field), contains('±0.5 dB'));
    field.remove('frequency');
    field.remove('absolute');
    expect(readingLabel(field), 'Gain');
    expect(readingTolerance(field), '±5%');
  });
  test('measurement options preserve the color scales under reversal', () {
    final fields = {
      'pair_vdiv': '2',
      'pair_vdiv2': '0,01',
      'sdiv': '0.0005',
      'dx': '10',
      'dy': '8',
      'crop': '5,12,90,80',
      'pair_vpp2': '0.04',
    };
    final result = pairOptions(fields, true);
    expect(result['vdiv2'], .01);
    expect(result['input'], 'cyan');
    expect(result['crop'], [5, 12, 90, 80]);
    expect(result.containsKey('vpp'), false);
    expect(result['vpp2'], .04);
    expect(
      () => pairOptions({...fields, 'sdiv': '0'}, false),
      throwsFormatException,
    );
  });
  test('sweep length limits and whitespace', () {
    expect(sweepValues('3k, 3.9k,4.3k'), ['3k', '3.9k', '4.3k']);
    expect(() => sweepValues('1,2,3,4,5,6,7,8'), throwsFormatException);
    expect(() => sweepValues(''), throwsFormatException);
  });
  test('circuit file dispatch', () {
    for (final suffix in ['ASC', 'cir', 'Net']) {
      expect(isCircuitFile('lab.$suffix'), true);
    }
    expect(isCircuitFile('lab.asc.png'), false);
  });
  test('numeric display', () {
    expect(numText(null), '—');
    expect(numText(1.234567), '1.2346');
  });
  test('grouped assignment progress formatting', () {
    final grouped = <String, dynamic>{
      'kind': 'assignment',
      'section_count': 7,
      'done_sections': 2,
      'done': 4,
      'count': 14,
    };
    expect(isGroupedLab(grouped), true);
    expect(catalogProgressText(grouped), '2/7 sections · 4 / 14 measurements');
    expect(isGroupedLab({'kind': 'experiment', 'done': 1, 'count': 5}), false);
  });
  test('practice and exam policy helpers', () {
    final lockedExam = <String, dynamic>{
      'mode': 'exam',
      'policy': {'results_released': false, 'hide_expected': true},
    };
    final releasedExam = <String, dynamic>{
      'mode': 'exam',
      'policy': {'results_released': true, 'hide_expected': true},
    };
    final practice = <String, dynamic>{'mode': 'practice', 'policy': {}};
    expect(isExamLocked(lockedExam), true);
    expect(isExpectedHidden(lockedExam), true);
    expect(modeLabel(lockedExam), 'Exam mode');
    expect(isExamLocked(releasedExam), false);
    expect(isExpectedHidden(releasedExam), false);
    expect(modeLabel(releasedExam), 'Exam · Released');
    expect(isExamLocked(practice), false);
    expect(modeLabel(practice), 'Practice');
  });
  test('two-channel options support four colours and reject duplicates', () {
    final fields = {
      'pair_vdiv': '1',
      'pair_vdiv2': '2',
      'sdiv': '0.0005',
      'dx': '10',
      'dy': '8',
    };
    final pair = pairOptions(
      fields,
      false,
      input: 'green',
      output: 'magenta',
    );
    expect(pair['input'], 'green');
    expect(pair['output'], 'magenta');
    expect(pair['vdiv'], 1.0);
    expect(pair['vdiv2'], 2.0);
    expect(
      () => pairOptions(fields, false, input: 'cyan', output: 'cyan'),
      throwsFormatException,
    );
    expect(
      () => pairOptions(fields, false, input: 'blue', output: 'cyan'),
      throwsFormatException,
    );
    final legacy = pairOptions(fields, true);
    expect(legacy['input'], 'cyan');
    expect(legacy['output'], 'yellow');
  });
  test('exam policy summary covers zero-leak and lock rules', () {
    final exam = <String, dynamic>{
      'mode': 'exam',
      'policy': {
        'results_released': false,
        'hide_expected': true,
        'ai_mode': 'hints_only',
        'max_hints': 1,
        'max_attempts': 2,
        'allow_photo_metrics': false,
        'allow_exploration': false,
      },
    };
    final lines = examPolicySummary(exam, submitted: true).join(' ');
    expect(lines, contains('hidden until results are released'));
    expect(lines, contains('Conceptual hints only'));
    expect(lines, contains('Attempt limit: 2'));
    expect(lines, contains('capture-only'));
    expect(lines, contains('Simulator exploration tools are disabled'));
    expect(lines, contains('Submitted'));
    final practice = <String, dynamic>{
      'mode': 'practice',
      'policy': {'results_released': true},
    };
    expect(examPolicySummary(practice), isEmpty);
    final released = <String, dynamic>{
      'mode': 'exam',
      'policy': {'results_released': true, 'hide_expected': true},
    };
    expect(examPolicySummary(released), isEmpty);
  });
  test('assignment totals aggregate section progress', () {
    final a = <String, dynamic>{
      'sections': [
        {'id': 1, 'done': 4, 'count': 4},
        {'id': 2, 'done': 1, 'count': 3},
        {'id': 3, 'done': 0, 'count': 2},
      ],
    };
    expect(assignmentTotals(a), {
      'done': 5,
      'count': 9,
      'done_sections': 1,
      'section_count': 3,
    });
  });
  test('EE operating region and metric notes', () {
    expect(
      eeDeviceSummary({
        'name': 'Q1',
        'model': 'QNPN',
        'region': 'Active',
        'vbe': 0.65,
        'vce': 4.2,
      }),
      contains('Q1 (QNPN) · Active'),
    );
    expect(
      eeDeviceSummary({
        'name': 'M1',
        'model': 'MN',
        'region': 'Saturation',
        'vgs': 3.0,
        'vds': 5.0,
      }),
      contains('Vgs 3.0000 V · Vds 5.0000 V'),
    );
    expect(metricNote('gain', {'gain': -80, 'vpp': 1.2}), contains('DC cutoff'));
    expect(metricNote('gain', {'gain': -80, 'vpp': 0.1}), isEmpty);
  });
  test('lab procedure steps and circuit defaults', () {
    expect(stepText({'page': 3, 'title': 'Build the filter'}), 'p. 3 · Build the filter');
    expect(stepText('Measure Vpp'), 'Measure Vpp');
    expect(
      circuitDefaults('V1 in 0 0\nR1 in out 1k\nR2 out 0 10k'),
      ['R1', '1k'],
    );
    expect(circuitDefaults('V1 in 0 0\nR1 in out 2.2k'), ['R1', '2.2k']);
  });
  testWidgets('narrow phone login has no layout overflow', (tester) async {
    tester.view.physicalSize = const Size(320, 640);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(const ScopeSense());
    expect(tester.takeException(), isNull);
    expect(find.text('Student workspace'), findsOneWidget);
  });
}
