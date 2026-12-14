// Owned by app_framework_2. Pages and integration import this library.
part 'kyc_local_catalog.dart';

final class KycChoice {
  const KycChoice({required this.label, required this.value});

  final String label;
  final String value;
}

final class KycChoiceRow {
  const KycChoiceRow({
    required this.screenId,
    required this.fieldId,
    required this.choice,
    this.parentValues = const {},
  });

  final String screenId;
  final String fieldId;
  final KycChoice choice;
  final Map<String, String> parentValues;
}

final class KycOptionResetRow {
  const KycOptionResetRow({
    required this.screenId,
    required this.parentFieldId,
    required this.childFieldId,
  });

  final String screenId;
  final String parentFieldId;
  final String childFieldId;
}

final class KycBirthYears {
  const KycBirthYears({required this.first, required this.last})
      : assert(first <= last);

  final int first;
  final int last;

  bool contains(int year) => first <= year && year <= last;
}

final class KycBirthYearRow {
  const KycBirthYearRow({
    required this.screenId,
    required this.fieldId,
    required this.years,
  });

  final String screenId;
  final String fieldId;
  final KycBirthYears years;
}

final class KycCatalog {
  const KycCatalog({
    this.choiceRows = _manifestChoiceRows,
    this.resetRows = _manifestResetRows,
    this.birthYearRows = _manifestBirthYearRows,
  });

  final List<KycChoiceRow> choiceRows;
  final List<KycOptionResetRow> resetRows;
  final List<KycBirthYearRow> birthYearRows;

  List<KycChoice> options(
    String screenId,
    String fieldId,
    Map<String, String> confirmedValues,
  ) {
    return List.unmodifiable(
      choiceRows.where((row) =>
        row.screenId == screenId &&
        row.fieldId == fieldId &&
        row.parentValues.entries.every(
          (parent) => confirmedValues[parent.key] == parent.value,
        ),
      ).map((row) => row.choice),
    );
  }

  KycChoice? choiceForValue(
    String screenId,
    String fieldId,
    String value,
    Map<String, String> confirmedValues,
  ) {
    for (final choice in options(screenId, fieldId, confirmedValues)) {
      if (choice.value == value) return choice;
    }
    return null;
  }

  KycBirthYears? birthYears(String screenId, String fieldId) {
    for (final row in birthYearRows) {
      if (row.screenId == screenId && row.fieldId == fieldId) return row.years;
    }
    return null;
  }

  Set<String> fieldsToClear(
    String screenId,
    String fieldId,
    String? previousValue,
    String confirmedValue,
  ) {
    if (previousValue == confirmedValue) return const {};
    final visited = <String>{fieldId};
    final pending = <String>[fieldId];
    while (pending.isNotEmpty) {
      final parent = pending.removeLast();
      for (final row in resetRows) {
        if (row.screenId == screenId &&
            row.parentFieldId == parent &&
            visited.add(row.childFieldId)) {
          pending.add(row.childFieldId);
        }
      }
    }
    visited.remove(fieldId);
    return Set.unmodifiable(visited);
  }
}

final class KycDraft {
  KycDraft(Map<String, String> fieldValues)
      : fieldValues = Map.unmodifiable(fieldValues);

  final Map<String, String> fieldValues;
}

enum KycSubmitOutcome { proceed, stay }

typedef KycProfileLoader = Future<Map<String, String>> Function();
typedef KycSubmitPolicy = Future<KycSubmitOutcome> Function(KycDraft);

final class KycBindings {
  const KycBindings({
    this.catalog = const KycCatalog(),
    this.loadProfile,
    this.loadCachedProfile,
    this.submitPersonal,
    this.submitWork,
    this.submitFamily,
    this.submitCombined,
  });

  final KycCatalog catalog;
  final KycProfileLoader? loadProfile;
  final KycProfileLoader? loadCachedProfile;
  final KycSubmitPolicy? submitPersonal;
  final KycSubmitPolicy? submitWork;
  final KycSubmitPolicy? submitFamily;
  final KycSubmitPolicy? submitCombined;
}
