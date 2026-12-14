  Map<String, dynamic>? _account;
  Future<Map<String, dynamic>>? _accountRequest;

  Future<Map<String, dynamic>> _readAccount() async {
    final token = _token;
    if (token == null) throw const UiFailure(message: 'Sign in to view your account.');
    if (_account case final account?) return account;
    final request = _accountRequest ??= _fetchAccount(token);
    try {
      return await request;
    } finally {
      if (identical(_accountRequest, request)) _accountRequest = null;
    }
  }

  Future<Map<String, dynamic>> _fetchAccount(String token) async {
    final data = await _data('/user/getUserInfo', {});
    if (_token != token) throw const UiOperationCancelled();
    if (data is! Map<String, dynamic>) {
      throw const UiFailure(message: 'Account information is unavailable.');
    }
    return _account = Map<String, dynamic>.unmodifiable(data);
  }

  Future<void> _loadPersonal(UiResultReceiver<PersonalIdentity> receiver) async {
    if (_token == null) {
      receiver.succeed(const PersonalIdentity());
      return;
    }
    try {
      final account = await _readAccount();
      receiver.succeed(PersonalIdentity(
        greetingName: _nonblankText(account[__GREETING_FIELD__]),
        phone: _nonblankText(account['mobile']),
      ));
    } on UiFailure catch (error) {
      receiver.fail(error);
    }
  }

  Future<void> _loadHome(UiResultReceiver<HomeSnapshot> receiver) async {
    final token = _token;
    if (token == null) {
      receiver.succeed(const HomeSnapshot());
      return;
    }
    try {
      Map<String, dynamic>? account;
      try {
        account = await _readAccount();
      } on UiFailure {
        // Loan display still uses the SDK result if the greeting is unavailable.
      }
      final data = await _data('/apply/getLoanCreditInfo', {});
      if (_token != token) throw const UiOperationCancelled();
      if (data != null && data is! Map<String, dynamic>) {
        throw const UiFailure(message: 'Loan information is unavailable.');
      }
      final loan = data as Map<String, dynamic>? ?? const <String, dynamic>{};
      final status = int.tryParse(loan['status']?.toString() ?? '');
      final available = _minorUnits(loan['availableAmount']);
      final amountUpTo = _maximumProductAmount(loan);
      final billId = _nonblankText(loan['paymentId']);
      final dueAmount = _minorUnits(loan['totalSurplusAmount'])
          ?? _minorUnits(loan['totalDueSurplusAmount']);
      final hasOrders = billId != null || (dueAmount != null && dueAmount > 0)
          || status == 5 || status == 6;
      final confirmedEmpty = !hasOrders && (data == null || dueAmount == 0);
      final visualState = switch (status) {
        0 || 2 => HomeVisualState.declined,
        1 => HomeVisualState.credited,
        3 => HomeVisualState.reviewing,
        4 => HomeVisualState.disbursing,
        5 || 6 => (available ?? 0) > 0 ? HomeVisualState.credited : HomeVisualState.uncredited,
        _ => confirmedEmpty ? HomeVisualState.noOrders
          : amountUpTo != null ? HomeVisualState.uncredited : null,
      };
      final periods = int.tryParse(loan['periods']?.toString() ?? '');
      final dueDate = _nonblankText(loan['dueDate']);
      receiver.succeed(HomeSnapshot(
        visualState: visualState,
        greetingName: _nonblankText(account?['firstName']),
        amountKobo: switch (visualState) {
          HomeVisualState.credited => available,
          HomeVisualState.reviewing || HomeVisualState.disbursing => _minorUnits(loan['applyAmount']),
          HomeVisualState.uncredited || HomeVisualState.noOrders => amountUpTo,
          _ => null,
        },
__HOME_REPAYMENT_FIELD__
        installmentLabel: periods == null || periods <= 0 ? null
          : '$periods ${periods == 1 ? 'Installment' : 'Installments'}',
        termDays: int.tryParse(loan['totalDay']?.toString() ?? ''),
        nearestBill: billId == null ? null : BillSummary(
          id: billId,
          amountKobo: dueAmount,
          dueDate: dueDate == null ? null : DateTime.tryParse(dueDate),
        ),
      ));
    } on UiFailure catch (error) {
      receiver.fail(error);
    }
  }

  String? _nonblankText(Object? value) =>
      value is String && value.trim().isNotEmpty ? value.trim() : null;

  int? _maximumProductAmount(Map<String, dynamic> loan) {
    int? maximum;
    for (final key in ['singleTerm', 'installment']) {
      final product = loan[key];
      final amount = _minorUnits(product is Map ? product['maxAmount'] : null);
      if (amount != null && (maximum == null || amount > maximum)) maximum = amount;
    }
    return maximum;
  }

  int? _minorUnits(Object? value) {
    if (value == null) return null;
    final match = RegExp(r'^(-?)(\d+)(?:\.(\d{1,2})0*)?$')
        .firstMatch(value.toString().trim());
    if (match == null) return null;
    final whole = BigInt.parse(match[2]!);
    final fraction = int.parse((match[3] ?? '').padRight(2, '0'));
    final amount = whole * BigInt.from(100) + BigInt.from(fraction);
    if (!amount.isValidInt) return null;
    return match[1] == '-' ? -amount.toInt() : amount.toInt();
  }
