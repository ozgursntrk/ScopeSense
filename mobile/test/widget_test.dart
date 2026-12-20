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
}
