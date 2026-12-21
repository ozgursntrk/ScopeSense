"""Semantic scope analysis for lab instructions (English and Turkish).

This module is the shared semantic guard used by signal extraction, variant
extraction, measurement requirements and sequential experiment understanding.
It decides which clauses of an instruction are operative and which are
prohibited, conditional, exceptions, optional, hypothetical examples, warnings,
historical observations, recommendations, comparisons, alternative
configurations, student-selected values or minimum/maximum restrictions.

The analyzer is deterministic and offline.  It never executes an instruction;
it only annotates scope and safe applicability so callers can avoid treating a
negated or conditional sentence as an unconditional configuration change.
"""

from __future__ import annotations

import re

from . import document_context as dc


def _re_compile(pattern, flags=0):
    return re.compile(pattern, flags | re.IGNORECASE)


def _re_search(pattern, string, flags=0):
    return re.search(pattern, string, flags | re.IGNORECASE)


def _re_match(pattern, string, flags=0):
    return re.match(pattern, string, flags | re.IGNORECASE)


def _re_split(pattern, string, maxsplit=0, flags=0):
    return re.split(pattern, string, maxsplit=maxsplit, flags=flags | re.IGNORECASE)


def _re_sub(pattern, repl, string, count=0, flags=0):
    return re.sub(pattern, repl, string, count=count, flags=flags | re.IGNORECASE)


SCOPE_KINDS = (
    "operative",
    "prohibition",
    "negation",
    "conditional",
    "exception",
    "optional",
    "hypothetical",
    "warning",
    "historical",
    "recommendation",
    "comparison",
    "alternative",
    "student_selected",
    "restriction",
    "preservation",
    "expected_reference",
    "measured_observation",
    "design",
    "discussion",
    "condition",
    "negative_fragment",
)

_TASK_KINDS = ("comparison", "design", "discussion")
_NON_AUTO_KINDS = {
    "prohibition",
    "negation",
    "conditional",
    "exception",
    "optional",
    "hypothetical",
    "warning",
    "historical",
    "recommendation",
    "comparison",
    "alternative",
    "student_selected",
    "restriction",
    "preservation",
    "expected_reference",
    "measured_observation",
    "design",
    "discussion",
    "condition",
    "negative_fragment",
}

_TARGET_PATTERN = (
    r"(?<![A-Za-z0-9])(?:"
    r"[RCLDQMUJ](?:_?[0-9]+[A-Za-z]?)(?![A-Za-z0-9])"
    r"|(?:RL|Rin|Rout|Rgen|Rload|RREF|Ri|Cin|Cout|Cbyp|Chi2?|Rf|Cf|Rs|Rd|"
    r"Rg1|Rg2)(?![A-Za-z0-9])"
    r")"
)
_TARGET_RE = _re_compile(_TARGET_PATTERN)
_STOP_TARGETS = {"DC", "AC", "CE", "CB", "CC", "CS", "CD", "IC", "OP"}

_ACTION_CUE_RE = _re_compile(
    r"\b(?:replac(?:e|es|ed|ing)|chang(?:e|es|ed|ing)|set|adjust|appl(?:y|ies|ied|ying)|"
    r"connect(?:s|ed|ing)?|disconnect(?:s|ed|ing)?|remov(?:e|es|ed|ing)|"
    r"delet(?:e|es|ed|ing)|omit(?:s|ted|ting)?|open(?:s|ed|ing)?|"
    r"short(?:s|ed|ing|[\s-]?circuit)?|bypass(?:es|ed|ing)?|"
    r"measur(?:e|es|ed|ing|ement)|record(?:s|ed|ing)?|observ(?:e|es|ed|ing)|"
    r"plot(?:s|ted|ting)?|captur(?:e|es|ed|ing)|print(?:s|ed|ing)?|"
    r"calculat(?:e|es|ed|ing)|comput(?:e|es|ed|ing)|determin(?:e|es|ed|ing)|"
    r"compar(?:e|es|ed|ing)|contrast(?:s|ed|ing)?|discuss(?:es|ed|ing)?|"
    r"explain(?:s|ed|ing)?|comment(?:s|ed|ing)?|describ(?:e|es|ed|ing)|"
    r"design(?:s|ed|ing)?|choos(?:e|es|ing)|select(?:s|ed|ing)?|"
    r"increas(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|reduc(?:e|es|ed|ing)|"
    r"rais(?:e|es|ed|ing)|lower(?:s|ed|ing)?|doubl(?:e|es|ed|ing)|"
    r"halv(?:e|es|ed|ing)|restor(?:e|es|ed|ing)|reset(?:s|ting)?|"
    r"repeat(?:s|ed|ing)?|keep(?:s|ing)?|leav(?:e|es|ing)|retain(?:s|ed|ing)?|"
    r"preserv(?:e|es|ed|ing)|use|construct(?:s|ed|ing)?|build(?:s|ing)?|"
    r"revers(?:e|es|ed|ing)|flip(?:s|ped|ping)?|swap(?:s|ped|ping)?|"
    r"insert(?:s|ed|ing)?|plac(?:e|es|ed|ing)|add(?:s|ed|ing)?|"
    r"attach(?:es|ed|ing)?|wir(?:e|es|ed|ing)|sweep(?:s|ing)?|"
    r"vary|varies|varied|report(?:s|ed|ing)?|save(?:s|d|ing)?|show(?:s|n|ing)?|"
    r"find(?:s|ing)?|state(?:s|d|ing)?|indicat(?:e|es|ed|ing)|not(?:e|es|ed|ing))\b|"
    r"\b(?:de[ğg]i[şs]tir(?:in(?:iz)?|elim)?|ayarla(?:y[ıi]n(?:[ıi]z)?)?|"
    r"uygula(?:y[ıi]n(?:[ıi]z)?)?|kullan(?:[ıi]n(?:[ıi]z)?)?|"
    r"kald[ıi]r(?:[ıi]n(?:[ıi]z)?)?|[çc][ıi]kar(?:[ıi]n(?:[ıi]z)?)?|"
    r"ekle(?:yin(?:iz)?)?|ba[ğg]la(?:y[ıi]n(?:[ıi]z)?)?|"
    r"kes(?:in(?:iz)?)?|a[çc](?:[ıi]n(?:[ıi]z)?)?|"
    r"k[ıi]sa\s+devre\s+(?:et|yap)(?:in|iniz)?|"
    r"[öo]l[çc](?:ün(?:üz)?|elim)?|kaydet(?:in(?:iz)?)?|"
    r"g[oö]zlemle(?:yin(?:iz)?)?|hesapla(?:y[ıi]n(?:[ıi]z)?)?|"
    r"bul(?:un(?:uz)?)?|kar[şs][ıi]la[şs]t[ıi]r(?:[ıi]n(?:[ıi]z)?)?|"
    r"tart[ıi][şs](?:[ıi]n(?:[ıi]z)?)?|a[çc][ıi]kla(?:y[ıi]n(?:[ıi]z)?)?|"
    r"tasarla(?:y[ıi]n(?:[ıi]z)?)?|se[çc](?:in(?:iz)?)?|"
    r"art[ıi]r(?:[ıi]n(?:[ıi]z)?)?|azalt(?:[ıi]n(?:[ıi]z)?)?|"
    r"d[uü][şs][uü]r(?:[üu]n(?:[üu]z)?)?|çiz(?:in(?:iz)?)?|"
    r"tekrarla(?:y[ıi]n(?:[ıi]z)?)?|geri\s+y[üu]kle(?:yin(?:iz)?)?|"
    r"d[öo]n(?:ün(?:üz)?)?|yap(?:[ıi]n(?:[ıi]z)?)?|"
    r"yerle[şs]tir(?:in(?:iz)?)?|tut(?:un(?:uz)?)?|b[ıi]rak(?:[ıi]n(?:[ıi]z)?)?|"
    r"kullan|tut|b[ıi]rak)\b"
)

_STEP_REF_RE = _re_compile(
    r"\b(?:steps?|ad[ıi]mlar[ıi]?|basamak(?:lar)?)\b[^.;\n]{0,40}|"
    r"\b(?:measurements?|[öo]l[çc][üu]mler?)\s+\d+(?:\s*(?:-|–|—|,|and|ve)\s*\d+)*"
)

_PRESERVATION_PATTERNS = (
    _re_compile(
        r"\b(?:without\s+(?:changing|altering|modifying|removing|touching|"
        r"disturbing|shorting|disconnecting)|leaving)\s+(?:the\s+)?"
        r"(?P<target>[A-Za-z][A-Za-z0-9_]{0,15})"
    ),
    _re_compile(
        r"\b(?:keep|leave|retain|preserve)\s+(?:the\s+)?"
        r"(?P<target>[A-Za-z][A-Za-z0-9_]{0,15})\s+"
        r"(?:unchanged|constant|fixed|intact|as\s+is|the\s+same)"
    ),
    _re_compile(
        r"\b(?P<target>[A-Za-z][A-Za-z0-9_]{0,15})\s+"
        r"(?:must\s+|should\s+|is\s+to\s+)?(?:remain|stay|be\s+kept)\s+"
        r"(?:unchanged|constant|fixed|intact)"
    ),
    _re_compile(
        r"\bwith\s+(?P<target>[A-Za-z][A-Za-z0-9_]{0,15})\s+"
        r"(?:unchanged|constant|fixed|intact)\b"
    ),
    _re_compile(
        r"\b(?P<target>[A-Za-z][A-Za-z0-9_]{0,15})"
        r"(?:'?y?[iıuü]|’?y?[ıiuü])?\s+(?:de[ğg]i[şs]tirmeden|"
        r"de[ğg]i[şs]tirmeksizin|bozmadan|kald[ıi]rmadan|dokunmadan|"
        r"sabit\s+tut(?:arak|up|un)|ayn[ıi]\s+b[ıi]rak(?:arak|ıp)?)"
    ),
    _re_compile(
        r"\b(?P<target>[A-Za-z][A-Za-z0-9_]{0,15})"
        r"(?:'?y?[iıuü]|’?y?[ıiuü])?\s+(?:de[ğg]eri\s+)?sabit\s+kal\w*"
    ),
    _re_compile(
        r"\bkeeping\s+all\s+other\s+(?:parameters?|settings?|conditions?|"
        r"components?)\s+(?:constant|unchanged|fixed)"
    ),
    _re_compile(
        r"\b(?:di[ğg]er\s+)?t[üu]m\s+di[ğg]er\s+(?:parametre|ayar|ko[şs]ul|"
        r"bile[şs]en)\w*\s+(?:sabit|de[ğg]i[şs]meden|ayn[ıi])\w*"
    ),
)

_NEGATION_EN_RE = _re_compile(
    r"\b(?:do\s+not|don't|dont|never|must\s+not|mustn't|should\s+not|"
    r"shouldn't|shall\s+not|may\s+not|cannot|can't|is\s+not\s+to|are\s+not\s+to|"
    r"not\s+to|avoid(?:\s+\w+)?|refrain\s+from|not\s+allowed|prohibited|"
    r"forbidden|no\s+need\s+to|need\s+not)\b|"
    r"\bnot\s+(?:replace|change|short|remove|disconnect|connect|set|apply|"
    r"use|measure|record|increase|decrease|reduce|raise|lower|bypass|reverse|"
    r"swap|place|insert|construct|restore|repeat)\b"
)
_NEGATION_TR_RE = _re_compile(
    r"\b(?:asla|sak[ıi]n|yasakt[ıi]r|yasak|caiz\s+de[ğg]il|"
    r"m[üu]mk[üu]n\s+de[ğg]il|gerek(?:mez|miyor)|ihtiya[çc]\s+yok|"
    r"de[ğg]i[şs]tirilmemelidir|yap[ıi]lmamal[ıi]d[ıi]r|"
    r"kullan[ıi]lmamal[ıi]d[ıi]r|kald[ıi]r[ıi]lmamal[ıi]d[ıi]r|"
    r"uygulanmamal[ıi]d[ıi]r|ba[ğg]lanmamal[ıi]d[ıi]r|"
    r"\w+(?:ma|me)m[ae]l[ıi]d[ıi]r)\b|"
    r"\b\w+(?:ma|me)(?:y[ıi])?n(?:[ıi]z)?\b|"
    r"\b(?:de[ğg]i[şs]tirme|kullanma|kald[ıi]rma|yapma|ba[ğg]lama|"
    r"uygulama|ayarlama|art[ıi]rma|azaltma|d[uü][şs][uü]rme)\b"
)
_PROHIBITION_NEGATION_EN_RE = _re_compile(
    r"\b(?:do\s+not|don't|dont|never|must\s+not|mustn't|should\s+not|"
    r"shouldn't|shall\s+not|may\s+not|cannot|can't|avoid(?:\s+\w+)?|"
    r"refrain\s+from|not\s+allowed|prohibited|forbidden)\b"
)
_NEGATION_FRAGMENT_EN_RE = _re_compile(
    r"^\s*(?:not|instead\s+of|rather\s+than)\b"
)

_RESTRICTION_BOUND = (
    r"(?P<bound>[+-]?\d+(?:[.,]\d+)?\s*(?:%|kHz|MHz|Hz|mVpp|Vpp|mV|V|"
    r"mA|uA|µA|A|mW|W|kΩ|kohm|MΩ|megohm|Ω|ohms?|uF|µF|nF|pF|F|"
    r"degrees?|deg|V/V|A/A|[kKmM]|meg)?(?:'?[uü]|’?[uü])?)"
)
_RESTRICTION_PATTERNS = (
    (
        "max",
        _re_compile(
            r"\b(?:do\s+not\s+exceed|must\s+not\s+exceed|should\s+not\s+"
            r"exceed|not\s+exceed|no\s+more\s+than|at\s+most|up\s+to|"
            r"limited\s+to|not\s+(?:be\s+)?greater\s+than|maximum(?:\s+allowed)?|"
            r"max\.?)\s*(?:(?:input|output|amplitude|voltage|current|frequency|"
            r"power|signal|load|resistance)\s+)?(?:of|=|:|is)?\s*" + _RESTRICTION_BOUND
        ),
    ),
    (
        "max",
        _re_compile(
            r"\b(?:keep|maintain|limit|hold)\b[^.;]{0,45}\b"
            r"(?:below|under|within|to)\s+" + _RESTRICTION_BOUND
        ),
    ),
    (
        "max",
        _re_compile(
            r"\b(?:en\s+fazla|maksimum|maks\.?|azami|a[şs]may[ıi]n|"
            r"ge[çc]meyin|a[şs]ma|ge[çc]me)\s*(?:olarak)?\s*"
            + _RESTRICTION_BOUND
        ),
    ),
    (
        "max",
        _re_compile(
            r"" + _RESTRICTION_BOUND
            + r"\s*(?:de[ğg]erini\s+)?(?:a[şs]may[ıi]n|ge[çc]meyin|a[şs]ma|"
            r"ge[çc]me)\b"
        ),
    ),
    (
        "min",
        _re_compile(
            r"\b(?:at\s+least|no\s+less\s+than|minimum(?:\s+required)?|"
            r"min\.?)\s*(?:of|=|:|is)?\s*" + _RESTRICTION_BOUND
        ),
    ),
    (
        "min",
        _re_compile(
            r"\b(?:keep|maintain|limit|hold)\b[^.;]{0,45}\b"
            r"(?:above|over)\s+" + _RESTRICTION_BOUND
        ),
    ),
    (
        "min",
        _re_compile(
            r"\b(?:en\s+az|minimum|min\.?|asgari)\s*(?:olarak)?\s*"
            + _RESTRICTION_BOUND
        ),
    ),
    (
        "max",
        _re_compile(
            r"(?:<=|≤)\s*" + _RESTRICTION_BOUND
        ),
    ),
    (
        "min",
        _re_compile(
            r"(?:>=|≥)\s*" + _RESTRICTION_BOUND
        ),
    ),
)

_WARNING_PREFIX_RE = _re_compile(
    r"^\s*(?:(?:warning|caution|important(?:\s+note)?|note)(?:\s*#?\s*\d+)?|"
    r"uyar[ıi]|dikkat|not)\s*[:;\-–—]\s*(?P<message>.*)$"
)
_WARNING_ANY_RE = _re_compile(
    r"\b(?:be\s+careful|caution|warning|uyar[ıi]|dikkat\s+edin|"
    r"dikkatli\s+olun)\b"
)
_HYPOTHETICAL_RE = _re_compile(
    r"\b(?:for\s+example|for\s+instance|e\.?g\.?|suppose|assume|"
    r"hypothetically|as\s+an?\s+(?:hypothetical\s+)?example|imagine|"
    r"consider\s+for\s+example|örne[ğg]in|ornegin|s[oö]z\s+gelimi|"
    r"varsay[ıi]l[ıi]m|varsay[ıi]m|varsayal[ıi]m|diyelim\s+ki|"
    r"farz\s+edelim|misal)\b"
)
_HISTORICAL_RE = _re_compile(
    r"\b(?:in\s+the\s+previous|previous(?:ly)?|earlier|last\s+(?:run|week|"
    r"lab|time|experiment)|we\s+(?:measured|observed|found|saw|recorded|"
    r"replaced|changed|used|obtained)|was\s+(?:measured|observed|found|"
    r"recorded|replaced|changed)|were\s+(?:measured|observed|found|recorded|"
    r"replaced|changed)|have\s+been\s+(?:measured|observed|found|recorded)|"
    r"had\s+been\s+(?:measured|observed|found|recorded)|used\s+to\s+be|"
    r"previously\s+(?:measured|observed)|önceki|ge[çc]en\s+(?:deney|lab\w*|"
    r"laboratuvar\w*|hafta|sefer)|daha\s+önce|az\s+önce|önceki\s+deneyde|önceki\s+sonu[çc]|"
    r"öl[çc]tük|g[oö]zlemledik|bulduk|kaydettik|g[oö]rdük|hesapladık|"
    r"öl[çc][üu]ld[üu]|g[oö]zlemlendi|kaydedildi|bulundu|yap[ıi]lm[ıi][şs]t[ıi])\b"
)
_MEASURED_OBS_RE = _re_compile(
    r"^\s*(?:the\s+)?(?:measured|observed|recorded)\b|"
    r"\b(?:measured|observed|recorded)\s+(?:value|result|output|gain|"
    r"voltage|current|frequency|data|curve|waveform|response|amplitude)\s+"
    r"(?:is|was|are|were|=|:)|"
    r"\b(?:öl[çc][üu]len|g[oö]zlemlenen|kaydedilen)\s+"
    r"(?:de[ğg]er|sonu[çc]|kazan[çc]|gerilim|ak[ıi]m|frekans|genlik)\w*\b"
)
_EXPECTED_REF_RE = _re_compile(
    r"^\s*(?:the\s+)?expected\b|"
    r"\bexpected\s+(?:value|result|output|gain|answer|response|"
    r"amplitude|voltage|current|frequency)\s+(?:is|was|are|=|:)|"
    r"^\s*(?:answer|solution|beklenen|cevap|sonu[çc])\b[^.;]{0,40}"
    r"(?:\bis\b|\b=|:)"
)
_RECOMMENDATION_RE = _re_compile(
    r"\b(?:it\s+is\s+(?:recommended|suggested|advisable)|"
    r"we\s+recommend|recommend(?:ed|ation)?\s+(?:to|that|using)|"
    r"suggest(?:ed|ion)?\s+(?:to|that|using)|advise[ds]?\s+(?:to|that)?|"
    r"good\s+practice\s+is|it\s+is\s+best\s+to|consider\s+"
    r"(?:replacing|using|changing|shorting|removing)|recommended\s+"
    r"(?:configuration|value|setting)|önerilir|öneriyoruz|tavsiye\s+"
    r"(?:edilir|ederiz)|uygun\s+olur|iyi\s+olur|tercih\s+edilir)\b"
)
_OPTIONAL_RE = _re_compile(
    r"\b(?:optional(?:ly)?|you\s+may|you\s+can|may\s+be\s+(?:replaced|"
    r"changed|set|used|connected|removed|omitted|shorted|bypassed)|"
    r"can\s+be\s+(?:replaced|changed|set|used|connected|removed|omitted|"
    r"shorted|bypassed)|if\s+desired|as\s+an\s+option|(?:is|are)\s+not\s+required|"
    r"need\s+not|does\s+not\s+have\s+to|free\s+to|optional\s+step|"
    r"iste[ğg]e\s+ba[ğg]l[ıi]\w*|opsiyonel|iste[ğg]inize\s+ba[ğg]l[ıi]\w*|"
    r"yapabilirsiniz|kullanabilirsiniz|de[ğg]i[şs]tirebilirsiniz|"
    r"se[çc]ebilirsiniz|gerekli\s+de[ğg]il|zorunlu\s+de[ğg]il)\b"
)
_ALTERNATIVE_RE = _re_compile(
    r"\b(?:alternatively|alternative(?:ly)?|as\s+an\s+alternative|"
    r"another\s+(?:option|configuration)|option\s+(?:[A-Z]|[12])|"
    r"either|otherwise|on\s+the\s+other\s+hand|"
    r"alternatif\s+olarak|ba[şs]ka\s+bir\s+se[çc]enek|di[ğg]er\s+bir\s+"
    r"se[çc]enek|se[çc]enek\s*[AB12])\b|"
    r"^\s*(?:or|instead|veya|ya\s+da)\b|"
    r"(?:\b\w+\s*=\s*)?\d+(?:[.,]\d+)?\s*[A-Za-zµΩ]*\s+"
    r"(?:or|veya|ya\s+da)\s+(?:\w+\s*=\s*)?\d+"
)
_STUDENT_SELECTED_RE = _re_compile(
    r"\b(?:student(?:'s|’s)?\s+(?:choice|discretion|selection)|"
    r"at\s+(?:your|the\s+student's|the\s+student’s)\s+discretion|"
    r"your\s+choice|choose\s+(?:a\s+|an\s+)?(?:value|resistor|capacitor|"
    r"component|appropriate\s+value|suitable\s+value)|"
    r"select\s+(?:a\s+|an\s+)?(?:value|resistor|capacitor|component|"
    r"appropriate\s+value|suitable\s+value)|"
    r"to\s+be\s+(?:chosen|selected|determined)\s+by\s+(?:the\s+)?student|"
    r"(?:appropriate|suitable)\s+(?:value|resistor|capacitor|component|part)|"
    r"any\s+reasonable\s+value|you\s+(?:choose|select|decide)|"
    r"fill\s+in\s+the\s+value|"
    r"value\s+(?:chosen|selected)\s+by\s+(?:the\s+)?student|"
    r"ö[ğg]renci\s+se[çc]imi|siz\s+(?:belirleyin|se[çc]in)|kendi\s+"
    r"de[ğg]erinizi|uygun\s+(?:bir\s+)?(?:de[ğg]er|diren[çc]\w*|"
    r"kondansat[oö]r\w*|bile[şs]en\w*|par[çc]a\w*)\s+se[çc](?:in|me)\w*|"
    r"de[ğg]eri\s+siz\s+belirleyin|istedi[ğg]iniz\s+de[ğg]eri|"
    r"serbest\s+se[çc]im)\b"
)
_EXCEPTION_RE = _re_compile(
    r"\b(?:except(?:\s+(?:for|when|if|that|during))?|with\s+the\s+"
    r"exception\s+of|other\s+than|apart\s+from|hari[çc]|istisna\s+olarak|"
    r"d[ıi][şs][ıi]nda)\b"
)
_DISCOURSE_PREFIX = (
    r"(?:(?:please|finally|also|then|next|now|again|first|second|lastly|"
    r"to\s+begin|in\s+particular)[,\s]+)?"
)
_TASK_COMPARISON_EN_RE = _re_compile(
    r"^\s*" + _DISCOURSE_PREFIX + r"(?:compare|contrast)\b"
)
_TASK_DISCUSSION_EN_RE = _re_compile(
    r"^\s*" + _DISCOURSE_PREFIX + r"(?:discuss|explain|comment|describe|interpret|"
    r"justify|summarize|why|what\s+(?:is|are)|how\s+(?:does|do|is|are))\b"
)
_TASK_DESIGN_EN_RE = _re_compile(
    r"^\s*" + _DISCOURSE_PREFIX + r"(?:design\b|(?:choose|select|determine|find|size|"
    r"specify)\b(?=[^.!?]{0,110}\b(?:to\s+(?:achieve|meet|satisfy|obtain|get|"
    r"have|deliver|provide|produce)|such\s+that|so\s+that|for\s+a\s+"
    r"[^.!?]{0,35}\b(?:gain|cutoff|frequency|impedance|bandwidth|filter|"
    r"amplifier)\b)))"
)
_TASK_TR_PATTERNS = (
    (
        "comparison",
        _re_compile(
            r"\b(?:kar[şs][ıi]la[şs]t[ıi]r(?:[ıi]n(?:[ıi]z)?)?|"
            r"k[ıi]yasla(?:y[ıi]n(?:[ıi]z)?)?)\b"
        ),
    ),
    (
        "discussion",
        _re_compile(
            r"\b(?:tart[ıi][şs](?:[ıi]n(?:[ıi]z)?)?|"
            r"a[çc][ıi]kla(?:y[ıi]n(?:[ıi]z)?)?|"
            r"yorumla(?:y[ıi]n(?:[ıi]z)?)?|neden|ni[çc]in)\b"
        ),
    ),
    (
        "design",
        _re_compile(
            r"\b(?:tasarla(?:y[ıi]n(?:[ıi]z)?)?|"
            r"se[çc](?:in(?:iz)?)?\s+[^.;]{0,40}\b(?:sa[ğg]lay|elde\s+et|i[çc]in)\w*)\b"
        ),
    ),
)
_DECLARATIVE_COMPARISON_RE = _re_compile(
    r"\b(?:versus|vs\.?|compared\s+with|difference\s+between|"
    r"larger\s+than|smaller\s+than|greater\s+than|less\s+than|higher\s+than|"
    r"lower\s+than|daha\s+b[üu]y[üu]k|daha\s+k[üu][çc][üu]k|farkl[ıi]d[ıi]r)\b"
)

_CONDITION_LEAD_EN_RE = _re_compile(
    r"^\s*(?P<marker>if|when|whenever|unless|provided\s+that|"
    r"assuming\s+that|in\s+case(?:\s+that)?|only\s+if|except\s+(?:when|if))\b"
)
_CONDITION_LEAD_TR_RE = _re_compile(
    r"^\s*(?P<marker>e[ğg]er|şayet|ne\s+zaman)\b"
)
_CONDITION_TRAIL_EN_RE = _re_compile(
    r"^(?P<action>.+?)\s*[,;]?\s+(?P<marker>if|when|whenever|unless|"
    r"provided\s+that|assuming\s+that|only\s+if|except\s+(?:when|if))\s+"
    r"(?P<condition>.+)$"
)
_CONDITION_TRAIL_MARKER_TR_RE = _re_compile(
    r"^(?P<action>.+?)[,;]?\s+(?P<marker>e[ğg]er|şayet)\s+"
    r"(?P<condition>.+)$"
)
_CONDITION_SUFFIX_RE = _re_compile(
    r"\b[\wçğıöşü]{2,}(?:ırsa|irse|ursa|ürse|arsa|erse|yorsa|yorsa|"
    r"olursa|olsa|ise|sa|se)\b"
)
_CONNECTOR_SPLIT_RE = _re_compile(
    r"\s*[,;]?\s*\b(?P<conn>but|however|yet|whereas|ancak|fakat|ama)\b\s*",
    re.IGNORECASE,
)
_AND_NEGATION_SPLIT_RE = _re_compile(
    r"\s*,?\s+(?:and|ve)\s+(?=(?:do\s+not|don't|dont|never|must\s+not|"
    r"should\s+not|avoid|not\b|asla|sak[ıi]n|\w+(?:ma|me)(?:y[ıi])?n))"
)
_NEG_FRAGMENT_SPLIT_RE = _re_compile(
    r"\s*,\s*(?=(?:not|instead\s+of|rather\s+than|de[ğg]il)\b)|"
    r"\s+(?=(?:instead\s+of|rather\s+than)\s+)"
)
_TURKISH_VALUE_NEG_ALT_RE = _re_compile(
    r"(?P<bad>(?:[+-]?\d+(?:[.,]\d+)?\s*[A-Za-zµΩ]*))\s+de[ğg]il\s+"
    r"(?P<good>[+-]?\d+(?:[.,][0-9]+)?\s*[A-Za-zµΩ]*)"
)


def _fold(text):
    return dc._fold(text)


def _clean(text):
    return _re_sub(r"\s+", " ", str(text or "").strip())


def _clamp(value):
    try:
        return round(max(0.0, min(1.0, float(value))), 3)
    except (TypeError, ValueError):
        return 0.5


def _targets(text):
    found = []
    for match in _TARGET_RE.finditer(str(text or "")):
        token = match.group(0).strip("'’")
        if token.upper() in _STOP_TARGETS:
            continue
        if token not in found:
            found.append(token)
    return found


def _split_condition_prefix(raw, marker_match, *, turkish=False):
    marker = marker_match.group("marker")
    rest = raw[marker_match.end() :]
    prefix = raw[: marker_match.end()]
    # Comma / colon separated condition.
    punct = _re_search(r"[,;:]", rest)
    if punct:
        condition = (prefix + rest[: punct.start()]).strip(" ,;:")
        action = rest[punct.end() :].strip()
        if action:
            return {
                "condition_text": condition,
                "action_text": action,
                "condition_marker": marker.lower(),
                "condition_polarity": (
                    "unless"
                    if _re_search(r"\bunless\b|except", marker)
                    else "if"
                ),
            }
    if turkish:
        suffix = _CONDITION_SUFFIX_RE.search(rest)
        if suffix:
            condition = (prefix + rest[: suffix.end()]).strip(" ,;:")
            action = rest[suffix.end() :].strip(" ,;:")
            if action:
                return {
                    "condition_text": condition,
                    "action_text": action,
                    "condition_marker": marker.lower(),
                    "condition_polarity": "if",
                }
    # No punctuation: find the first clear action verb after the condition.
    cue = _ACTION_CUE_RE.search(rest)
    if cue:
        condition = (prefix + rest[: cue.start()]).strip(" ,;:")
        action = rest[cue.start() :].strip(" ,;:")
        if condition and action:
            return {
                "condition_text": condition,
                "action_text": action,
                "condition_marker": marker.lower(),
                "condition_polarity": (
                    "unless"
                    if _re_search(r"\bunless\b|except", marker)
                    else "if"
                ),
            }
    return None


def _split_conditional(raw):
    text = str(raw or "").strip()
    if not text:
        return None
    match = _CONDITION_LEAD_EN_RE.match(text)
    if match:
        # "If desired" / "if needed" express optionality, not a semantic
        # conditional branch around an experiment action.
        if _re_match(
            r"^\s*if\s+(?:desired|needed|wanted|you\s+wish)\b", text
        ):
            return None
        split = _split_condition_prefix(text, match)
        if split:
            return split
    match = _CONDITION_LEAD_TR_RE.match(text)
    if match:
        split = _split_condition_prefix(text, match, turkish=True)
        if split:
            return split
    # Trailing English condition ("Replace R1 ... if ...").
    match = _CONDITION_TRAIL_EN_RE.match(text)
    if match:
        marker = match.group("marker")
        return {
            "condition_text": (marker + " " + match.group("condition")).strip(),
            "action_text": match.group("action").strip(),
            "condition_marker": marker.lower(),
            "condition_polarity": (
                "unless" if marker.lower().startswith(("unless", "except")) else "if"
            ),
        }
    match = _CONDITION_TRAIL_MARKER_TR_RE.match(text)
    if match:
        marker = match.group("marker")
        return {
            "condition_text": (marker + " " + match.group("condition")).strip(),
            "action_text": match.group("action").strip(),
            "condition_marker": marker.lower(),
            "condition_polarity": "if",
        }
    # Turkish SOV: "Çıkış kırpılırsa R1'i 33k yapın." (suffix on the first clause)
    # Do not treat English words ending in "ise" ("advise") or "sa"/"se" as
    # Turkish conditional suffixes.
    lead_suffix = _re_match(
        r"^(?P<condition>[^,;:]*?\b[\wçğıöşü]{2,}(?:ırsa|irse|ursa|ürse|"
        r"arsa|erse|yorsa|yorsa|olursa|olsa)\b)\s+(?P<action>.+)$",
        text,
    )
    if lead_suffix is None:
        lead_suffix = _re_match(
            r"^(?P<condition>[^,;:]*(?:^|\s)ise)\s+(?P<action>.+)$",
            text,
        )
    if lead_suffix and _ACTION_CUE_RE.search(lead_suffix.group("action")):
        return {
            "condition_text": lead_suffix.group("condition").strip(" ,;:"),
            "action_text": lead_suffix.group("action").strip(),
            "condition_marker": "ise",
            "condition_polarity": "if",
        }
    return None


def _split_connectors(segment):
    """Split a segment on clause-level connectors and negation fragments."""
    text = str(segment or "").strip()
    if not text:
        return []
    result = []
    # Split ", and" only when it joins another clause, not an Oxford-comma
    # list item such as "enumerate rin, rout, av, and VSW".
    raw_parts = _re_split(
        r"\s*;\s*|\s*,\s*and\s+(?=(?:do\s+not|don't|dont|never|must\s+not|"
        r"should\s+not|avoid|replace|change|set|adjust|measure|record|plot|"
        r"calculate|compute|determine|connect|disconnect|remove|delete|short|"
        r"bypass|reverse|swap|insert|place|add|apply|increase|decrease|reduce|"
        r"raise|lower|double|halve|restore|repeat|compare|discuss|explain|"
        r"design|choose|select|keep|leave|use)\b)|\s+and\s+remember\s+to\s+",
        text,
    )
    for raw_part in raw_parts:
        raw_part = raw_part.strip()
        if not raw_part:
            continue
        match = _TURKISH_VALUE_NEG_ALT_RE.search(raw_part)
        if match:
            raw_part = (
                raw_part[: match.start()]
                + match.group("good")
                + raw_part[match.end() :]
            )
        chunks = []
        cursor = 0
        pending_conn = None
        for cm in _CONNECTOR_SPLIT_RE.finditer(raw_part):
            chunk = raw_part[cursor : cm.start()].strip(" ,;")
            if chunk:
                chunks.append({"text": chunk, "connector": pending_conn})
                pending_conn = None
            pending_conn = cm.group("conn").lower()
            cursor = cm.end()
        tail = raw_part[cursor:].strip(" ,;")
        if tail:
            chunks.append({"text": tail, "connector": pending_conn})
        if not chunks:
            chunks.append({"text": raw_part.strip(), "connector": None})
        expanded = []
        for chunk in chunks:
            txt = chunk["text"]
            conn = chunk["connector"]
            matches = list(_AND_NEGATION_SPLIT_RE.finditer(txt))
            if not matches:
                expanded.append({"text": txt, "connector": conn})
                continue
            cursor = 0
            for match in matches:
                before = txt[cursor : match.start()].strip(" ,;")
                if before:
                    expanded.append({"text": before, "connector": conn})
                    conn = None
                cursor = match.end()
            tail = txt[cursor:].strip(" ,;")
            if tail:
                expanded.append({"text": tail, "connector": conn or "and"})
        for chunk in expanded:
            txt = chunk["text"]
            conn = chunk["connector"]
            neg_match = _NEG_FRAGMENT_SPLIT_RE.search(txt)
            if not neg_match:
                result.append({"text": txt, "connector": conn})
                continue
            before = txt[: neg_match.start()].strip(" ,;")
            if before:
                result.append(
                    {
                        "text": before,
                        "connector": conn,
                        "_negative_fragment": False,
                    }
                )
            frag = txt[neg_match.start() :].strip(" ,;")
            if frag:
                result.append(
                    {
                        "text": frag,
                        "connector": "not",
                        "_negative_fragment": True,
                    }
                )
    return result


def _extract_preservation(text):
    """Return (cleaned_text, preserved_targets, preserve_all)."""
    cleaned = str(text or "")
    preserved = []
    preserve_all = False
    for pattern in _PRESERVATION_PATTERNS:
        for match in list(pattern.finditer(cleaned)):
            groups = match.groupdict()
            target = groups.get("target")
            if target:
                if dc._is_designator_token(target) or _TARGET_RE.fullmatch(target.strip("'’")):
                    if target not in preserved:
                        preserved.append(target.strip("'’"))
            if "all other" in match.group(0).lower() or "tüm diğer" in _fold(match.group(0)):
                preserve_all = True
            cleaned = cleaned.replace(match.group(0), " ")
    cleaned = _clean(cleaned).strip(" ,;")
    if cleaned in {".", ":", "-", "–", "—"}:
        cleaned = ""
    # "keeping all other parameters constant" leaves a sentence intact.
    if _re_search(
        r"\b(?:keeping\s+all\s+other|t[üu]m\s+di[ğg]er)\b",
        text or "",
    ):
        preserve_all = True
    return cleaned, preserved, preserve_all


def _extract_restrictions(text):
    raw = str(text or "")
    bounds = []
    for kind, pattern in _RESTRICTION_PATTERNS:
        match = pattern.search(raw)
        if not match:
            continue
        bound = _clean(match.group("bound") if "bound" in match.groupdict() else "")
        if not bound:
            continue
        # Avoid double-reporting "10 V" as both max and min.
        item = {
            "bound": bound,
            "kind": kind,
            "raw": match.group(0).strip(),
            "value_text": (
                _re_search(r"[+-]?\d+(?:[.,]\d+)?", bound).group(0)
                if _re_search(r"[+-]?\d+(?:[.,]\d+)?", bound)
                else None
            ),
            "unit": (
                _re_search(
                    r"(%|kHz|MHz|Hz|mVpp|Vpp|mV|V|mA|uA|µA|A|mW|W|kΩ|"
                    r"kohm|MΩ|megohm|Ω|ohms?|uF|µF|nF|pF|F|degrees?|deg|V/V|A/A)",
                    bound,
                ).group(1)
                if _re_search(
                    r"(%|kHz|MHz|Hz|mVpp|Vpp|mV|V|mA|uA|µA|A|mW|W|kΩ|"
                    r"kohm|MΩ|megohm|Ω|ohms?|uF|µF|nF|pF|F|degrees?|deg|V/V|A/A)",
                    bound,
                )
                else None
            ),
            "start": match.start(),
            "end": match.end(),
        }
        if not any(
            item["bound"] == existing["bound"]
            and item["raw"] == existing["raw"]
            for existing in bounds
        ):
            bounds.append(item)
        break
    return bounds


def _find_task_hint(text):
    raw = str(text or "")
    first_action = _ACTION_CUE_RE.search(raw)
    action_position = first_action.start() if first_action else None
    for kind, pattern in (
        ("comparison", _TASK_COMPARISON_EN_RE),
        ("discussion", _TASK_DISCUSSION_EN_RE),
        ("design", _TASK_DESIGN_EN_RE),
    ):
        match = pattern.match(raw)
        if match and (action_position is None or match.start() <= action_position):
            # Leading task imperatives win even if a later clause mentions a
            # measurement verb; measurement_requirements handles the task.
            return kind, match.start()
    # Turkish task verbs (SOV): use the earliest task verb unless an
    # operational action verb appears before it.
    tr_best = []
    for kind, pattern in _TASK_TR_PATTERNS:
        for match in pattern.finditer(raw):
            tr_best.append((match.start(), kind))
    if tr_best:
        tr_best.sort(key=lambda item: item[0])
        position, kind = tr_best[0]
        if action_position is None or position <= action_position:
            return kind, position
    return None, None


def _has_negative_fragment(segment, connector, flag):
    text = str(segment or "").strip()
    if flag or connector == "not":
        return True
    # "Note: ..." / "Not: ..." warning prefixes are not English negative
    # fragments ("Not: R1'i değiştirmeyin." was misread as a fragment).
    if _WARNING_PREFIX_RE.match(text):
        return False
    if _NEGATION_FRAGMENT_EN_RE.match(text):
        return True
    if _re_match(r"^\s*de[ğg]il\b", text):
        return True
    return False


def _classify_segment(
    text,
    *,
    connector=None,
    negative_fragment=False,
    condition_info=None,
    forced_hypothetical=False,
    parent_source_text=None,
):
    raw = _clean(text)
    if not raw:
        return None
    source = raw
    # Preservation phrases are local constraints, not prohibitions.
    cleaned_preservation, preserved_targets, preserve_all = _extract_preservation(raw)
    work_text = cleaned_preservation or raw
    targets = _targets(raw)
    package = {
        "text": source,
        "action_text": work_text,
        "connector": connector,
        "targets": targets,
        "preserved_targets": preserved_targets,
        "preserve_all": preserve_all,
        "negated": False,
        "negated_targets": [],
        "conditional": False,
        "condition_text": None,
        "condition_polarity": None,
        "condition_marker": None,
        "optional": False,
        "hypothetical": False,
        "historical": False,
        "warning": False,
        "recommendation": False,
        "comparison": False,
        "alternative": False,
        "student_selected": False,
        "restriction": False,
        "restriction_bounds": [],
        "task_hint": None,
        "operative": False,
        "auto_applicable": False,
        "requires_instructor_confirmation": False,
        "reason": None,
        "scope_kind": "operative",
        "confidence": 0.95,
    }

    if condition_info:
        package["conditional"] = True
        package["condition_text"] = condition_info.get("condition_text")
        package["condition_polarity"] = condition_info.get("condition_polarity")
        package["condition_marker"] = condition_info.get("condition_marker")
    if forced_hypothetical:
        package["hypothetical"] = True

    if negative_fragment or _has_negative_fragment(raw, connector, negative_fragment):
        package.update(
            scope_kind="negative_fragment",
            negated=True,
            action_text="",
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="negated_fragment",
            confidence=0.92,
        )
        if targets:
            package["negated_targets"] = list(targets)
        return package

    # Task imperatives (comparison / discussion / design) are valid tasks but
    # never auto-configuration operations.
    task_kind, task_position = _find_task_hint(work_text)
    has_action_cue = bool(_ACTION_CUE_RE.search(work_text))

    # Hypo examples.
    if package["hypothetical"] or _HYPOTHETICAL_RE.search(raw):
        package.update(
            scope_kind="hypothetical",
            hypothetical=True,
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="hypothetical_or_example",
            confidence=0.9,
        )
        if targets:
            package["preserved_targets"] = list(
                dict.fromkeys(package["preserved_targets"] + [])
            )
        return package

    # Warning prefixes/anywhere.
    warning_match = _WARNING_PREFIX_RE.match(raw)
    warning_any = bool(_WARNING_ANY_RE.search(raw))
    warning_message = warning_match.group("message").strip() if warning_match else None
    if warning_match or warning_any:
        package["warning"] = True
        package["warning_text"] = warning_message or raw
        # Still collect prohibition/restriction metadata inside a warning.
        restriction_bounds = _extract_restrictions(raw)
        negated_cue = bool(
            _PROHIBITION_NEGATION_EN_RE.search(work_text)
            or _NEGATION_TR_RE.search(work_text)
            or _re_search(r"\bnot\s+(?:to\s+\w+|exceed|cause|allow)\b", work_text)
        )
        if restriction_bounds:
            package["restriction"] = True
            package["restriction_bounds"] = restriction_bounds
        if negated_cue:
            package["negated"] = True
            package["negated_targets"] = list(targets)
            if _re_search(r"\b(?:change|modify|alter|replace|short|remove|disconnect|bypass)\b", work_text):
                package["preserved_targets"] = list(
                    dict.fromkeys(package["preserved_targets"] + targets)
                )
        package.update(
            scope_kind="warning",
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="warning_or_caution",
            confidence=0.92,
        )
        return package

    # Historical observations, measured results and expected values.
    if _HISTORICAL_RE.search(work_text) and not task_kind:
        package.update(
            scope_kind="historical",
            historical=True,
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="historical_observation",
            confidence=0.88,
        )
        return package
    if _EXPECTED_REF_RE.search(work_text) and not task_kind:
        package.update(
            scope_kind="expected_reference",
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="expected_reference_not_instruction",
            confidence=0.9,
        )
        return package
    if _MEASURED_OBS_RE.search(work_text) and not task_kind:
        package.update(
            scope_kind="measured_observation",
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="measured_observation_not_instruction",
            confidence=0.9,
        )
        return package
    if _re_search(
        r"\b(?:you\s+can\s+also\s+determine|from\s+this\s+curve\s+you\s+can)\b",
        raw,
    ) and _EXPECTED_REF_RE.search(raw):
        package.update(
            scope_kind="expected_reference",
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="expected_reference_not_instruction",
            confidence=0.9,
        )
        return package

    # Recommendations.
    if _RECOMMENDATION_RE.search(work_text):
        package.update(
            scope_kind="recommendation",
            recommendation=True,
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="recommendation_not_mandatory",
            confidence=0.86,
        )
        if condition_info:
            package["conditional"] = True
            package["requires_instructor_confirmation"] = True
        return package

    # Task hints (comparison / design / discussion).
    if task_kind:
        package.update(
            scope_kind=task_kind,
            task_hint=task_kind,
            comparison=(task_kind == "comparison"),
            operative=True,
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason=f"{task_kind}_task",
            confidence=0.91,
        )
        task_bounds = _extract_restrictions(work_text)
        if task_bounds:
            package["restriction"] = True
            package["restriction_bounds"] = task_bounds
        return package

    # Student-selected values.
    if _STUDENT_SELECTED_RE.search(work_text):
        package.update(
            scope_kind="student_selected",
            student_selected=True,
            auto_applicable=False,
            requires_instructor_confirmation=True,
            reason="student_selected_value",
            confidence=0.86,
        )
        return package

    # Exception clauses.
    if _EXCEPTION_RE.search(work_text) and not condition_info:
        package.update(
            scope_kind="exception",
            auto_applicable=False,
            requires_instructor_confirmation=True,
            reason="exception_clause",
            confidence=0.82,
        )
        exception_match = _EXCEPTION_RE.search(work_text)
        package["exception_text"] = raw
        package["targets"] = targets
        if exception_match:
            package["exception_targets"] = _targets(raw[exception_match.start() :])
        return package

    # Optional actions (May / optional / can be ...).  A minimum/maximum bound
    # such as "No less than 1 kΩ may be used" is a restriction, not an option.
    if _OPTIONAL_RE.search(work_text) and not _extract_restrictions(work_text):
        package.update(
            scope_kind="optional",
            optional=True,
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="optional_action",
            confidence=0.86,
        )
        if condition_info:
            package["required_confirmation"] = True
            package["requires_instructor_confirmation"] = True
        return package

    # Alternative configurations.
    if _ALTERNATIVE_RE.search(work_text):
        package.update(
            scope_kind="alternative",
            alternative=True,
            auto_applicable=False,
            requires_instructor_confirmation=True,
            reason="alternative_configuration",
            confidence=0.82,
        )
        return package

    # Restrictions (maximum/minimum bounds).
    restriction_bounds = _extract_restrictions(work_text)
    if restriction_bounds:
        package["restriction"] = True
        package["restriction_bounds"] = restriction_bounds
        package["negated"] = bool(
            _PROHIBITION_NEGATION_EN_RE.search(work_text)
            or _NEGATION_TR_RE.search(work_text)
        )
        package.update(
            scope_kind="restriction",
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="min_max_restriction",
            confidence=0.88,
        )
        if condition_info:
            package["conditional"] = True
            package["requires_instructor_confirmation"] = True
        return package

    # Prohibition / negation.
    neg_en = _PROHIBITION_NEGATION_EN_RE.search(work_text)
    neg_tr = _NEGATION_TR_RE.search(work_text)
    if neg_en or neg_tr:
        negative_clause = bool(
            neg_en
            or neg_tr
            or _re_search(r"\bnot\b", work_text)
        )
        package["negated"] = True
        package["negated_targets"] = list(targets)
        change_verb = bool(
            _re_search(
                r"\b(?:chang(?:e|es|ed|ing)|modif(?:y|ies|ied|ying)|"
                r"alter(?:s|ed|ing)?|replac(?:e|es|ed|ing)|"
                r"short(?:s|ed|ing|[\s-]?circuit)?|"
                r"remov(?:e|es|ed|ing)|disconnect(?:s|ed|ing)?|"
                r"bypass(?:es|ed|ing)?|swap(?:s|ped|ping)?|"
                r"revers(?:e|es|ed|ing)|connect(?:s|ed|ing)?|set|"
                r"measur(?:e|es|ed|ing|ement)|record(?:s|ed|ing)?|"
                r"us(?:e|es|ed|ing)|appl(?:y|ies|ied|ying)|"
                r"delet(?:e|es|ed|ing)|omit(?:s|ted|ting)?|"
                r"open(?:s|ed|ing)?|increas(?:e|es|ed|ing)|"
                r"decreas(?:e|es|ed|ing)|reduc(?:e|es|ed|ing)|"
                r"doubl(?:e|es|ed|ing)|halv(?:e|es|ed|ing))\b|"
                r"de[ğg]i[şs]tir|kullan|yap|kald[ıi]r|k[ıi]sa\s+devre|"
                r"ba[ğg]la|kes|a[çc]|uygula|art[ıi]r|azalt|d[uü][şs][uü]r|"
                r"[öo]l[çc]",
                work_text,
            )
        )
        if change_verb and targets:
            package["preserved_targets"] = list(
                dict.fromkeys(package["preserved_targets"] + targets)
            )
        if condition_info:
            package["conditional"] = True
            package["condition_text"] = condition_info.get("condition_text")
            package["condition_polarity"] = condition_info.get("condition_polarity")
            package["condition_marker"] = condition_info.get("condition_marker")
        package.update(
            scope_kind="prohibition" if change_verb or has_action_cue else "negation",
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="prohibited_action" if change_verb or has_action_cue else "negated_statement",
            confidence=0.92 if negative_clause else 0.85,
        )
        if condition_info:
            package["requires_instructor_confirmation"] = True
        return package

    # Declarative comparisons are not operative configurations.
    if _DECLARATIVE_COMPARISON_RE.search(work_text):
        package.update(
            scope_kind="comparison",
            comparison=True,
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="comparison_statement",
            confidence=0.85,
        )
        return package

    # Condition wrapping an otherwise ordinary action clause.
    if condition_info:
        package.update(
            scope_kind="conditional",
            conditional=True,
            operative=False,
            auto_applicable=False,
            requires_instructor_confirmation=True,
            reason="conditional_instruction",
            confidence=0.86,
        )
        package["action_text"] = work_text
        return package

    # Preservation-only clauses are constraints, not concrete modifications.
    if preserved_targets and not has_action_cue:
        package.update(
            scope_kind="preservation",
            operative=True,
            auto_applicable=False,
            requires_instructor_confirmation=False,
            reason="preservation_constraint",
            confidence=0.9,
        )
        return package

    # Ordinary operative action.
    package.update(
        scope_kind="operative",
        operative=True,
        auto_applicable=True,
        requires_instructor_confirmation=False,
        reason=None,
        confidence=0.95,
    )
    return package


def _split_clauses(text):
    """Return a flat list of raw clause descriptors."""
    raw = str(text or "").strip()
    if not raw:
        return []
    # A prefixed warning/note applies to the complete sentence even when its
    # message contains semicolons or contrast connectors.
    if _WARNING_PREFIX_RE.match(raw):
        return [
            {
                "text": raw,
                "connector": None,
                "condition_info": None,
                "forced_hypothetical": bool(_HYPOTHETICAL_RE.search(raw)),
                "_negative_fragment": False,
            }
        ]
    # Top-level semicolons always separate independent clauses.  Analyze the
    # conditional relation per semicolon segment so
    # "Replace R2; if the output clips, replace R1" keeps R2 operative.
    segments = [piece.strip() for piece in _re_split(r"\s*;\s*", raw) if piece.strip()]
    descriptors = []
    for segment in segments:
        conditional = _split_conditional(segment)
        if conditional:
            action_text = conditional["action_text"]
            subpieces = _split_connectors(action_text)
            if not subpieces:
                subpieces = [{"text": action_text, "connector": None}]
            first = True
            for piece in subpieces:
                descriptors.append(
                    {
                        "text": piece["text"],
                        "connector": None if first else piece.get("connector"),
                        "condition_info": conditional if first else None,
                        "forced_hypothetical": bool(_HYPOTHETICAL_RE.search(segment)),
                        "_negative_fragment": bool(piece.get("_negative_fragment")),
                    }
                )
                first = False
            continue
        for piece in _split_connectors(segment):
            descriptors.append(
                {
                    "text": piece.get("text", ""),
                    "connector": piece.get("connector"),
                    "condition_info": None,
                    "forced_hypothetical": bool(_HYPOTHETICAL_RE.search(segment)),
                    "_negative_fragment": bool(piece.get("_negative_fragment")),
                }
            )
    return descriptors


def analyze_instruction_scope(text, *, page=1, figure_ref=None):
    """Analyze one sentence/instruction and return scoped clauses + evidence."""
    raw = str(text or "").strip()
    if not raw:
        return {
            "source_text": "",
            "source_page": page,
            "figure_ref": figure_ref,
            "language": "en",
            "clauses": [],
            "operative_text": "",
            "scope_kind": "none",
            "scope_kinds": [],
            "operative": False,
            "auto_applicable": False,
            "has_auto_applicable_clause": False,
            "preserved_targets": [],
            "negated_targets": [],
            "warnings": [],
            "restrictions": [],
            "conditions": [],
            "alternatives": [],
            "reasons": [],
            "requires_instructor_confirmation": False,
            "ambiguity_reason": None,
            "confidence": 0.5,
            "confidence_profile": dc.make_confidence_profile(
                explicit=0.5,
                overall=0.5,
                method="instruction_scope",
            ),
            "evidence_type": "instruction_scope",
            "evidence": [],
        }
    language = "tr" if _re_search(r"[çğıöşüÇĞİÖŞÜ]|(?i:\b(?:ve|ile|için|değil|yapın|ölçün)\b)", raw) else "en"
    if _re_search(r"[A-Za-z]", raw) and _re_search(
        r"\b(?:the|with|and|replace|measure|do|not)\b", raw
    ) and _re_search(r"[çğıöşüÇĞİÖŞÜ]|(?i:\b(?:değil|yapın|ölçün|ve)\b)", raw):
        language = "mixed"
    descriptors = _split_clauses(raw)
    clauses = []
    for index, descriptor in enumerate(descriptors):
        clause = _classify_segment(
            descriptor.get("text", ""),
            connector=descriptor.get("connector"),
            negative_fragment=descriptor.get("_negative_fragment", False),
            condition_info=descriptor.get("condition_info"),
            forced_hypothetical=descriptor.get("forced_hypothetical", False),
            parent_source_text=raw,
        )
        if clause is None:
            continue
        clause["index"] = index
        clause["source_page"] = page
        clause["source_text"] = raw
        clause["figure_ref"] = figure_ref
        # Preserve preservation targets extracted from conditions too.
        clauses.append(clause)
    # Additional condition clues (hypothetical markers inside condition text).
    for clause in clauses:
        if clause.get("condition_text") and _HYPOTHETICAL_RE.search(clause["condition_text"]):
            clause["hypothetical"] = True
            clause["scope_kind"] = "hypothetical"
            clause["auto_applicable"] = False
    # A sentence-level prohibition between clauses can still apply globally if
    # conjunction splitting did not separate it; clause splitting handles the
    # common "but" / semicolon / "and do not" forms.
    auto_clauses = [
        clause
        for clause in clauses
        if clause.get("scope_kind") == "operative"
        and clause.get("operative")
        and clause.get("auto_applicable")
    ]
    operative_text = " ; ".join(
        clause.get("action_text") or clause.get("text") or ""
        for clause in auto_clauses
        if (clause.get("action_text") or clause.get("text"))
    ).strip()
    if not auto_clauses:
        # Conditional/student-selected/alternative clauses also have action text
        # available to callers through their clause records.
        operative_text = ""
    preserved_targets = []
    negated_targets = []
    warnings = []
    restrictions = []
    conditions = []
    alternatives = []
    for clause in clauses:
        for target in clause.get("preserved_targets") or []:
            if target not in preserved_targets:
                preserved_targets.append(target)
        for target in clause.get("negated_targets") or []:
            if target not in negated_targets:
                negated_targets.append(target)
        if clause.get("warning"):
            warnings.append(
                {
                    "kind": "warning",
                    "text": clause.get("warning_text") or clause.get("text"),
                    "scope_kind": clause.get("scope_kind"),
                    "source_text": raw,
                    "source_page": page,
                    "requires_instructor_confirmation": bool(
                        clause.get("requires_instructor_confirmation")
                    ),
                }
            )
        if clause.get("recommendation"):
            warnings.append(
                {
                    "kind": "recommendation",
                    "text": clause.get("text"),
                    "scope_kind": clause.get("scope_kind"),
                    "source_text": raw,
                    "source_page": page,
                    "requires_instructor_confirmation": bool(
                        clause.get("requires_instructor_confirmation")
                    ),
                }
            )
        if clause.get("restriction"):
            for bound in clause.get("restriction_bounds") or []:
                restrictions.append({**bound, "clause_index": clause["index"]})
        if clause.get("conditional"):
            conditions.append(
                {
                    "condition_text": clause.get("condition_text"),
                    "polarity": clause.get("condition_polarity"),
                    "marker": clause.get("condition_marker"),
                    "clause_index": clause["index"],
                    "action_text": clause.get("action_text"),
                }
            )
        if clause.get("alternative"):
            alternatives.append(
                {
                    "text": clause.get("text"),
                    "action_text": clause.get("action_text"),
                    "clause_index": clause["index"],
                }
            )
    scope_kinds = [clause["scope_kind"] for clause in clauses]
    primary_kind = (
        scope_kinds[0]
        if len(set(scope_kinds)) == 1
        else ("mixed" if scope_kinds else "none")
    )
    requires_confirmation = any(
        clause.get("requires_instructor_confirmation") for clause in clauses
    )
    ambiguity = None
    if requires_confirmation:
        reasons = [clause.get("reason") for clause in clauses if clause.get("requires_instructor_confirmation")]
        if reasons:
            ambiguity = next((item for item in reasons if item), None)
    confidence = (
        min(clause.get("confidence", 0.95) for clause in clauses)
        if clauses
        else 0.5
    )
    evidence = dc.make_evidence(
        page,
        raw,
        figure_ref,
        "instruction_scope",
        confidence,
        ambiguity,
        requires_confirmation,
    )
    has_ambiguous = any(
        clause.get("scope_kind")
        in (
            "conditional",
            "alternative",
            "exception",
            "student_selected",
            "hypothetical",
            "optional",
            "recommendation",
            "warning",
            "restriction",
        )
        or clause.get("negated")
        for clause in clauses
    )
    profile = dc.make_confidence_profile(
        explicit=0.95 if auto_clauses else None,
        ambiguous=0.85 if has_ambiguous else None,
        conflicting=0.82 if any(clause.get("scope_kind") == "alternative" for clause in clauses) else None,
        overall=confidence,
        method="instruction_scope",
    )
    result = {
        "source_text": raw,
        "source_page": page,
        "figure_ref": figure_ref,
        "language": language,
        "clauses": clauses,
        "operative_clauses": [clause for clause in clauses if clause.get("operative")],
        "auto_applicable_clauses": auto_clauses,
        "non_operative_clauses": [
            clause for clause in clauses if not clause.get("auto_applicable")
        ],
        "operative_text": operative_text,
        "scope_kind": primary_kind,
        "scope_kinds": scope_kinds,
        "operative": any(clause.get("operative") for clause in clauses),
        "auto_applicable": bool(auto_clauses),
        "has_auto_applicable_clause": bool(auto_clauses),
        "preserved_targets": preserved_targets,
        "negated_targets": negated_targets,
        "warnings": warnings,
        "restrictions": restrictions,
        "conditions": conditions,
        "alternatives": alternatives,
        "reasons": list(
            dict.fromkeys(
                clause["reason"] for clause in clauses if clause.get("reason")
            )
        ),
        "requires_instructor_confirmation": requires_confirmation,
        "ambiguity_reason": ambiguity,
        "confidence": confidence,
        "confidence_profile": profile,
        "evidence_type": evidence["evidence_type"],
        "evidence": [evidence],
    }
    dc.ensure_evidence_fields(result, [evidence])
    return result


def scope_operative_text(text, *, page=1, figure_ref=None):
    """Return the safe operative action text for an instruction."""
    return analyze_instruction_scope(text, page=page, figure_ref=figure_ref)[
        "operative_text"
    ]


def is_scope_operative(text, *, page=1, figure_ref=None):
    return analyze_instruction_scope(text, page=page, figure_ref=figure_ref)[
        "auto_applicable"
    ]


def canonical_scope_kind(text):
    return analyze_instruction_scope(text)["scope_kind"]


def extract_scope_constraints(text, *, page=1, figure_ref=None):
    """Return preserved targets, warnings, restrictions and conditions."""
    scope = analyze_instruction_scope(text, page=page, figure_ref=figure_ref)
    return {
        "preserved_targets": list(scope["preserved_targets"]),
        "negated_targets": list(scope["negated_targets"]),
        "warnings": list(scope["warnings"]),
        "restrictions": list(scope["restrictions"]),
        "conditions": list(scope["conditions"]),
    }
