"""Resolve country-specific KYC enums and declared birth-year bounds."""

import json
import re
import unicodedata
from pathlib import Path

from .common_utils import match_app_country


# Each row describes a field meaning, including equivalent catalog groups.
_MEANINGS = (
    ('gender', 'sex', 'género', 'sexo', 'genre', '性别'),
    ('relationship', 'contact relationship', 'relationship to applicant', 'relation',
     'parentesco', 'grau de parentesco', 'lien de parenté', '联系人关系', '关系'),
    ('educationDegree', 'education level', 'level of education', 'educational attainment',
     'nivel de estudios', 'escolaridade', 'niveau d’études', '学历', '教育程度'),
    ('workStatus', 'occupation', 'workInformationNew', 'job title', 'profession',
     'ocupación', 'profissão', '职业'),
    ('employmentType', 'workInformation', 'workInformationNewPortuguese', 'employment status',
     'tipo de empleo', 'situação profissional', 'statut professionnel', '就业状态', '工作类型'),
    ('workInformation2', 'secondary work information'),
    ('monthlyIncome', 'incomeStatus', 'monthly salary', 'income range', 'ingreso mensual',
     'renda mensal', 'revenu mensuel', '月收入', '月薪'),
    ('hasOtherOutstandingLoans', 'existing outstanding loans', 'other loans',
     'do you have any other outstanding loans', 'do you have other loans',
     'tiene otros préstamos pendientes', 'possui outros empréstimos em aberto',
     '是否有其他未结清贷款', '是否有其他贷款'),
    ('maritalStatus', 'estado civil', 'situation matrimoniale', '婚姻状况'),
    ('religion', 'religión', 'religião', '宗教'),
    ('salaryFrequency', 'pay frequency', 'payment frequency', 'frecuencia de pago', '发薪频率'),
    ('payday', 'salary payment day', 'pay day', 'día de pago', '发薪日'),
    ('loanReason', 'loanPurpose', 'purpose of loan', 'motivo del préstamo', '贷款用途'),
    ('identityDocumentType', 'id type', 'document type', 'tipo de documento', '证件类型'),
    ('currentEmploymentDuration', 'yearsOfEmployment', 'employment duration', 'job tenure', '工龄'),
    ('currentResidenceDuration', 'residence duration', 'time at current residence', '居住时长'),
    ('externalDebtAmount', 'outstanding debt amount', '其他贷款余额'),
    ('industry', 'business sector', 'sector laboral', '行业'),
    ('numberOfChildren', 'children count', 'número de hijos', '子女数量'),
    ('repaymentMethod', 'loan repayment method', 'método de reembolso', '还款方式'),
    ('residenceRegionKatoId', 'residence region KATO ID'),
)


def _words(value):
    value = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', str(value or ''))
    value = ''.join(c for c in unicodedata.normalize('NFKD', value) if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[^\W_]+', value.casefold()))


_ROLES = {_words(alias): group[0] for group in _MEANINGS for alias in group}
_CONTACT_RELATION = re.compile(
    r'\b(?:relationship|relation|parentesco|联系人关系)\b'
)


def _meaning(value):
    words = _words(value)
    if words in _ROLES:
        return _ROLES[words]
    words = re.sub(r'^(?:please )?(?:(?:select|choose|enter|confirm) )?(?:your )?', '', words)
    if _CONTACT_RELATION.search(words) and re.search(r'\b(?:contacts?|contacto|contato)\b', words):
        return 'relationship'
    if (re.search(r'\b(?:loans?|lenders?)\b', words)
            and re.search(r'\b(?:outstanding|unpaid|unsettled)\b', words)
            and re.search(r'\b(?:other|existing|current|currently)\b', words)
            and not re.search(r'\b(?:amount|balance|total|how much)\b', words)):
        return 'hasOtherOutstandingLoans'
    return _ROLES.get(words)


def read_kyc_form_data(document, root, appid):
    from .interaction_inputs import source_file

    fields = document.get('fields', [])
    catalog_path = Path(__file__).parent / 'resources' / 'country_kyc.json'
    countries = json.loads(catalog_path.read_text(encoding='utf-8'))
    country = match_app_country(appid, countries) if appid else None
    groups = countries.get(country, {})
    sources, choices, dates = {}, [], []
    for field in fields:
        selector = str(field.get('optionsSource') or '')
        choice_selector = bool(re.match(r'^choices\b', selector))
        if selector and not choice_selector:
            continue  # Explicit Region/City selectors remain owned by the dependent catalog.
        role = next((role for key in ('semanticRole', 'label', 'description', 'field', 'elementId')
                     if (role := _meaning(field.get(key)))), None)
        date = field.get('valueType') == 'date'
        source = field.get('dataSource')
        data = {}
        if source:
            path = source_file(root, source, {'.json'})
            if path not in sources:
                sources[path] = json.loads(path.read_text(encoding='utf-8-sig'))
            if isinstance(sources[path], dict):
                data = sources[path]
        if date:
            if 'birthYearMin' in data or 'birthYearMax' in data:
                minimum, maximum = data.get('birthYearMin'), data.get('birthYearMax')
                if not (type(minimum) is int and type(maximum) is int and 1 <= minimum <= maximum <= 9999):
                    raise ValueError(f'{source}: invalid birthYearMin/birthYearMax for {field["field"]}')
                dates.append({'screenId': field['screenId'], 'field': field['field'],
                              'elementId': field['elementId'], 'birthYearMin': minimum, 'birthYearMax': maximum})
            continue
        rules = field.get('rulesByMode', {}).values()
        picker = any(rule.get('writeBackToHtmlForm') or rule.get('sheetSelectionOnly') for rule in rules)
        kyc_source = 'birthYearMin' in data or 'birthYearMax' in data
        if not ((role and (choice_selector or 'choices' in data or picker or 'options' in field))
                or (kyc_source and (choice_selector or ('choices' in data and picker)))):
            continue

        identity = {key: field[key] for key in ('screenId', 'field', 'elementId')}
        matches = [key for key in groups if role and _meaning(key) == role]
        if len(matches) == 1:
            key = matches[0]
            choices.append(dict(identity, role=role, catalogKey=key, options=groups[key]))
        else:
            reason = ('missing_country_catalog' if not country else
                      'unknown_field_meaning' if not role else
                      'ambiguous_option_group' if matches else 'missing_option_group')
            choices.append(dict(identity, role=role, options=[], status=reason))
    return {'country': country, 'choiceFields': choices, 'birthYearFields': dates}


def render_compose_kyc_options(namespace, data):
    """Keep option labels and enum values sourced from generated data, outside screen code."""
    choices, dates = data['choiceFields'], data['birthYearFields']
    if not choices and not dates:
        return None

    def literal(value):
        return json.dumps(value, ensure_ascii=False).replace('$', r'\$')

    package = f'{namespace}.kycdata'
    groups = {row['catalogKey']: row['options'] for row in choices if row.get('catalogKey')}
    lines = [f'package {package}', '', '// Generated from the country KYC catalog and declared design data.',
             'object KycFormOptions {', '    data class Choice(val label: String, val value: String)', '']
    for index, options in enumerate(groups.values()):
        lines.append(f'    private val group{index} = listOf(')
        lines.extend(f'        Choice({literal(row["label"])}, {literal(row["value"])}),' for row in options)
        lines.extend(['    )', ''])
    group_indexes = {key: i for i, key in enumerate(groups)}
    lines.append('    private val choices = mapOf<Pair<String, String>, List<Choice>>(')
    for row in choices:
        key = row.get('catalogKey')
        if key:
            lines.append(f'        Pair({literal(row["screenId"])}, {literal(row["field"])}) to group{group_indexes[key]},')
    lines.extend(['    )', '', '    private val birthYears = mapOf<Pair<String, String>, IntRange>('])
    for row in dates:
        lines.append(f'        Pair({literal(row["screenId"])}, {literal(row["field"])})'
                     f' to ({row["birthYearMin"]}..{row["birthYearMax"]}),')
    lines.extend(['    )', '', '    fun options(screenId: String, field: String): List<Choice> =',
                  '        choices[Pair(screenId, field)].orEmpty()', '',
                  '    fun choiceForValue(screenId: String, field: String, value: String): Choice? =',
                  '        options(screenId, field).singleOrNull { it.value == value }', '',
                  '    fun birthYears(screenId: String, field: String): IntRange? =',
                  '        birthYears[Pair(screenId, field)]', '}', ''])
    return {'path': f'app/src/main/java/{package.replace(".", "/")}/KycFormOptions.kt', 'content': '\n'.join(lines)}
