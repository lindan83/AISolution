  Future<KycSubmitOutcome> _submitKyc(KycDraft draft) async {
    await _data(__SUBMIT_ORIGIN__, draft.fieldValues);
    await _data(__FINISH_ORIGIN__, const {});
    return KycSubmitOutcome.proceed;
  }

  String _kycBirthday(String value) {
    if (RegExp(r'^\d{2}/\d{2}/\d{4}$').hasMatch(value)) return value;
    final parts = value.split('-');
    if (RegExp(r'^\d{4}-\d{2}-\d{2}$').hasMatch(value)) {
      return '${parts[2]}/${parts[1]}/${parts[0]}';
    }
    throw const UiFailure(message: 'The date of birth is invalid.');
  }

