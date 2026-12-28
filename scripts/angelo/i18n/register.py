# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How each catalogue addresses the person, and the check that keeps it to one form (no ``bpy``).

A language with a formal and an informal "you" reads as unedited when a product switches between them: 2.1.0's German
said "Sie" in 1,005 lines and "du" in 60 (UI/UX audit GF-1, 2026-11-26), and every lane's new strings could add either.
Each language keeps the form its catalogue already used most (the census in ``doc/angelo/localization.rst``), and
``offending(language, text, source)`` names the other form's words in a translation. Languages without the distinction in
their pronouns (Japanese, Korean, Thai, Arabic, Vietnamese' "bạn") are listed with ``None``: nothing to check.

The markers are pronouns, possessives and the sentence-initial imperatives that only one form uses, never verb endings
in the middle of a sentence (Spanish "usa" is also "he uses"). A marker list is a language fact, not tuned to a string.
"""

import re

_I = re.I


def _words(*words, flags=_I):
    return re.compile(r"(?<![\w’'-])(?:" + "|".join(words) + r")(?![\w’'-])", flags)


def _capitalized(*words):
    """Each word as written and with a capital first letter (a sentence's first word), never in capitals."""
    return [form for word in words for form in (word, word[0].upper() + word[1:])]


# The words that join a clause, after which a command can stand as at a sentence's start ("…, dann versuche es erneut",
# "y vuelve", "puis réessaie", "e tenta"; native-autorig r19, 2.2.0).
JOINS = {"de": ("dann", "und", "oder", "bitte", "danach"), "es": ("y", "e", "o", "u", "luego", "después", "entonces"),
         "fr": ("puis", "et", "ou", "ensuite", "alors"), "pt": ("e", "ou", "depois", "então"),
         "pt-BR": ("e", "ou", "depois", "então"), "it": ("e", "o", "poi", "quindi"), "en": ("then", "and", "or")}


def _initial(*verbs, joins=(), medial=None):
    """An imperative at the start of a sentence (the only place a command to the person stands), or at the start of a
    clause: after a colon, semicolon or comma, or a joining word (``JOINS``), where it is written in lower case
    ("…: hazlos locales primero", "…, dann versuche es"). A Spanish form with an attached "lo"/"la" has its plural too
    ("Hazlos"). ``medial`` is the verbs that count inside a sentence (default all): a form that is also a third or
    other person there ("y mira": "and looks") counts only where a sentence starts."""
    verbs = verbs + tuple(verb + "s" for verb in verbs if verb.endswith(("lo", "la")))
    inside = [verb for verb in verbs if medial is None or verb in medial or verb[:-1] in medial]
    lower = [verb[0].lower() + verb[1:] for verb in inside]
    joined = r"|(?<![\w’'-])(?:" + "|".join(joins) + r")\s+" if joins else ""
    clause = (r"|(?:[:;,]\s+" + joined + r")(?:" + "|".join(lower) + r")") if lower else ""
    return re.compile(r"(?:(?:^|[.!?:;]\s+|[«“\"(¡¿]\s*)(?:" + "|".join(verbs) + r")" + clause + r")(?![\w’'-])")


# Only imperatives no other form shares: "Usa", "Abre" or "Crea" are also the third person a tooltip describes with
# ("Uses the GPU"), so they never count; an attached pronoun ("Inténtalo") or an irregular form ("Haz") does.
ES_TU_IMPERATIVES = ("Haz", "Ten", "Pon", "Sal", "Ven", "Di", "Inténtalo", "Pruébalo", "Ábrelo", "Ábrela", "Elígelo",
                     "Elígela", "Elígelos", "Selecciónalo", "Selecciónala", "Guárdalo", "Guárdala", "Ciérralo",
                     "Ciérrala", "Cámbialo", "Cámbiala", "Revísalo", "Revísala", "Actívalo", "Actívala", "Conéctalo",
                     "Conéctala", "Añádelo", "Añádela", "Úsalo", "Úsala", "Hazlo", "Hazla", "Ponlo", "Ponla", "Dile",
                     "Dime", "Vuelve a intentarlo", "Espera a", "Mira", "Muévelo", "Muévela", "Muéstralo", "Muéstrala",
                     "Cámbiale", "Escríbelo", "Escríbela", "Bórralo", "Bórrala", "Ocúltalo", "Ocúltala", "Expórtalo",
                     "Expórtala")

# Spanish leaves the pronoun out, so a tú verb is often the only mark ("donde puedes restaurarlo", "cuando quieras"):
# the second person of common verbs, present and subjunctive, leaving out every form that is also a noun ("cierres",
# "selecciones", "pruebas", "copias", "cargas", "haces": beams) or English ("uses").
ES_TU_VERBS = ("puedes", "puedas", "quieres", "quieras", "tienes", "tengas", "necesitas", "necesites", "debes", "debas",
               "estás", "estés", "eres", "seas", "sabes", "sepas", "eliges", "elijas", "abres", "abras", "escribes",
               "escribas", "pulsas", "pulses", "hagas", "compartes", "compartas", "confías", "confíes",
               "prefieres", "prefieras", "añades", "añadas", "veas", "sigas", "intentes", "instales", "conectes",
               "arrastres", "muevas", "edites", "ejecutes", "actives", "desactives", "aceptes", "revises", "guardas",
               "guardes", "vuelves", "vuelvas", "cambias", "cambies", "pides", "pidas", "hayas", "pegues", "borres",
               "elimines", "termines", "empieces", "recibas", "envíes")


# Inside a sentence "ven" is also "they see", "sal" salt, "di" "I gave", "mira" and "espera" "looks" and "waits".
ES_TU_MEDIAL = tuple(verb for verb in ES_TU_IMPERATIVES if verb not in ("Ven", "Sal", "Di", "Mira", "Espera a"))

# German du-imperatives carry no pronoun ("Wähle ein Foto") but differ from every other form; nouns written the same
# ("Suche", "Teile", "Frage", "Stelle") are left out.
DE_DU_IMPERATIVES = ("Wähle", "Klicke", "Öffne", "Gib", "Frag", "Tippe", "Ziehe", "Lege", "Prüfe", "Drücke", "Melde",
                     "Starte", "Schließe", "Beschreibe", "Füge", "Nutze", "Verwende", "Speichere", "Lösche", "Aktiviere",
                     "Deaktiviere", "Wechsle", "Versuche", "Warte", "Sieh", "Lies", "Hole", "Hol", "Schalte", "Verbinde",
                     "Installiere", "Entferne", "Benenne", "Lass", "Lasse", "Setze", "Zeichne", "Markiere", "Kopiere",
                     "Trenne", "Ändere", "Beende", "Schick", "Schicke", "Erstelle", "Bestätige", "Brich", "Lade",
                     "Gehe", "Geh", "Mach", "Mache", "Sag", "Sage", "Bewege", "Probiere", "Behalte", "Schau", "Verschiebe")
# Written in lower case after a colon, where German nouns ("Blende": aperture, fade) never are.
DE_DU_AFTER_COLON = ("blende", "zeige", "benenne", "verschiebe", "wähle", "öffne", "mache", "lösche")
# French tu-imperatives are mostly the third person too ("Ajoute": "adds"); these few are not.
FR_TU_IMPERATIVES = ("Choisis", "Saisis", "Fais", "Mets", "Attends", "Reviens", "Va", "Connecte-toi", "Patiente")

# Italian courtesy imperatives (the Lei form) without "Lei": "Scelga un file" where the house says "Scegli". Each is also
# the third person subjunctive ("che Angelo legga … e scriva"), so they count only where a sentence starts; forms that are
# also nouns ("Controlli": checks, "Faccia": face, "Selezioni": selections) are left out.
IT_LEI_IMPERATIVES = ("Scelga", "Clicchi", "Prema", "Apra", "Inserisca", "Attenda", "Riprovi", "Salvi", "Chiuda",
                      "Aggiunga", "Trascini", "Tocchi", "Digiti", "Scriva", "Verifichi", "Installi", "Riavvii", "Acceda",
                      "Vada", "Metta", "Dica", "Tenga", "Venga")

TR_SEN = ("sen", "seni", "sana", "senin", "sende", "senden", "seninle")

# code: (chosen form, pattern of the other form's words) ; None: no formal/informal distinction to keep.
FORMS = {
    # The plural informal too ("euch", "euer"/"eure..."), as a message to a team might use: only "Sie" is formal.
    "de": ("Sie", re.compile(_words("du", "dich", "dir", "dein", "deine", "deinen", "deinem", "deiner", "deines",
                                    "euch", "euer", "eure", "euren", "eurem", "eurer", "eures").pattern
                             + "|(?P<imperative>" + _initial(*DE_DU_IMPERATIVES, joins=JOINS["de"]).pattern
                             + r"|(?-i:[:;]\s+(?:" + "|".join(DE_DU_AFTER_COLON) + r"))(?![\w’'-]))", _I)),
    # "ton", "ta" and "tes" are possessives only before the noun they qualify: "Ton" (tone) stands alone, after an
    # article or before "de", and "ta" is also a language code ("Locale code: ta."); "tienne" is also tenir's
    # subjunctive ("pour qu'il tienne"), so only "le tien" / "la tienne" count.
    "fr": ("vous", re.compile(_words("tu", "toi", "te").pattern
                              + r"|(?<![\w’'-])t['’](?=[^\W\d_])"
                              + r"|(?<![\w’'-])(?<!le )(?<!un )(?<!du )(?<!au )(?<!ce )(?:ton|ta|tes)"
                                r"(?=\s+(?!de\b|d’|du\b|des\b)\w)"
                              + r"|(?<![\w’'-])(?:le|la|les)\s+tien(?:ne)?s?(?![\w’'-])"
                              + "|" + _initial(*FR_TU_IMPERATIVES, joins=JOINS["fr"]).pattern
                              # An imperative with its object pronoun after a hyphen: "rends-les", "fais-le" (the
                              # vous form ends in -ez, "rendez-les"; "allons-y" is the nous form; "Rendez-vous" a noun).
                              + r"|(?<![\w’'-])(?!\w*(?:ez|ons)-|faites-|dites-)\w+-(?:le|la|les|moi|lui|leur)(?![\w’'-])", _I)),
    # Case-aware: "TI" is the IT department ("su departamento de TI"), never "ti".
    "es": ("usted", re.compile(_words(*_capitalized("tú", "tu", "tus", "te", "ti", "contigo", "tuyo", "tuya", "tuyos",
                                                    "tuyas"), flags=0).pattern + "|" + _initial(
                                   *ES_TU_IMPERATIVES, joins=JOINS["es"], medial=ES_TU_MEDIAL).pattern
                               + "|" + _words(*_capitalized(*ES_TU_VERBS), flags=0).pattern)),
    "it": ("tu", re.compile(_words("Lei", "Suo", "Sua", "Suoi", "Sue", flags=0).pattern + "|"
                            + _initial(*IT_LEI_IMPERATIVES, medial=()).pattern)),
    "nl": ("je", re.compile(r"(?<![\d}] )(?<![\d}])" + _words("u", "uw", "uwe").pattern, _I)),   # "3 u": uur
    "pl": ("ty (impersonal or second person)", _words("Pan", "Pani", "Państwo", "Pana", "Panu", "Panią", flags=0)),
    "pt": ("você / third person", _words("tu", "teu", "tua", "teus", "tuas", "contigo", "te")),
    "pt-BR": ("você", _words("tu", "teu", "tua", "teus", "tuas", "contigo")),
    "ru": ("вы", _words("ты", "тебя", "тебе", "тобой", "твой", "твоя", "твоё", "твое", "твои", "твоего", "твоей",
                        "твоих", "твоим")),
    "sv": ("du", _words("Ni", "Er", "Ert", "Era", flags=0)),
    # Capitalized, "Sen" is also the "thou" unit's name in a label ("Kare Sen"): a capital counts only where a sentence
    # starts, with more words after it.
    "tr": ("siz", re.compile(_words(*TR_SEN, flags=0).pattern + r"|(?:^|[.!?:;]\s+)(?:"
                             + "|".join(word.capitalize() for word in TR_SEN) + r")(?=\s+\w)")),
    "id": ("Anda", _words("kamu", "kau", "engkau", "dikau")),
    "hi": ("आप", re.compile("(?<![\u0900-\u097f])(?:तुम्हारा|तुम्हारी|तुम्हारे|तुम्हें|तुमसे|तुमने|तुम|तू|तेरा|तेरी|तेरे|तुझे)"
                           "(?![\u0900-\u097f])")),   # Devanagari vowel signs are not word characters to re.
    # "mày" is also the second syllable of compounds: "lông mày" / "chân mày" (eyebrow), "mặt mày" (face), "mày mò"
    # (to tinker), "mày râu" (men); only the pronoun on its own is the informal "you" (face-rig's brow labels, 2.2.0).
    "vi": ("bạn", re.compile(r"(?<![\w’'-])(?<!lông )(?<!chân )(?<!mặt )mày(?! mò| râu)(?![\w’'-])", _I)),
    "zh": ("您", re.compile("(?<!迷)你")),   # 迷你: "mini", a transliteration.
    "zh-TW": ("您", re.compile("(?<!迷)你")),
    "ar": None, "ja": None, "ko": None, "th": None,
}


def chosen(code):
    form = FORMS.get(code)
    return form[0] if form else None


# A regular familiar imperative is written as the third person in Spanish, French and Portuguese ("Elige": "choose" or
# "chooses"; "Clique", "Escolhe"), and a tooltip may describe its operator in the third person ("Agrega las imágenes":
# "adds the images"). Only a verb whose subject can only be the person (choosing, clicking or pressing, tapping,
# typing, dragging, trying) is then a command, and only where the English source's sentence is one too ("Choose where
# a hand goes"; never "Chooses"): there it is the familiar form, where the house says "Elija" / "Cliquez" / "Escolha".
SAME_AS_THIRD = {
    "es": ("Elige", "Escoge", "Pulsa", "Presiona", "Arrastra", "Intenta", "Toca", "Teclea", "Vuelve a intentarlo"),
    "fr": ("Clique", "Appuie", "Tape", "Essaie", "Essaye", "Glisse", "Réessaie", "Recommence"),   # "Touche": a key.
    "pt-BR": ("Escolhe", "Clica", "Pressiona", "Digita", "Arrasta", "Tenta", "Experimenta"),
}
SAME_AS_THIRD["pt"] = SAME_AS_THIRD["pt-BR"]
COMMANDS = ("choose", "pick", "click", "press", "tap", "type", "drag", "try", "retry", "hit", "touch", "swipe")


# German writes the first person singular like a du-imperative ("Ich verstehe und bestätige"): a clause joined after
# "ich" in its sentence is the speaker's own.
_FIRST_PERSON = re.compile(r"\b[Ii]ch\b(?![^.!?]*[.!?]\s)")


def offending(code, text, source=None, descriptions=False):
    """The words in ``text`` that belong to the form ``code`` does not use (empty when none or no distinction).

    With the English ``source``, a familiar imperative written like the third person (``SAME_AS_THIRD``) counts at a
    clause's start where the source sentence it translates has a command ("Choose …", "…, then try again"), unless the
    verb is joined to a clause with its own subject ("O aplicativo pausa e tenta"); a description ("Chooses …",
    "Angelo opens it and makes …") has none. ``descriptions``: the source's imperatives describe an operator or a
    property, as Blender writes every tooltip ("Try to keep global shape"), which Spanish, French and Portuguese
    translate in the operator's third person; the ambiguous verbs then never count (Blender's own catalogue)."""
    form = FORMS.get(code)
    if not form or not text:
        return []
    # Format placeholders ("{dir}", "{u}") are Python field names, never translated pronouns; keep "{}" so
    # adjacent-unit guards such as Dutch "{count} u" still see the closing brace.
    text = re.sub(r"\{[^{}]*\}", "{}", text)
    found = []
    for match in form[1].finditer(text):
        word = match[0].strip(" .!?:;,«“\"(¡¿")
        # The first person counts in the word's own sentence only ("Ich stimme zu. Öffne die Datei" is a command).
        if code == "de" and match.group("imperative") and _FIRST_PERSON.search(text, 0, match.end() - len(word)):
            continue
        found.append(word)
    verbs = SAME_AS_THIRD.get(code)
    if not (verbs and source) or descriptions:
        return found
    heads = {verb.split()[0].lower(): verb for verb in verbs}
    sentences, english = _sentences(text), _sentences(source)
    pairs = zip(sentences, english) if len(sentences) == len(english) else [(text, source)]
    for sentence, origin in pairs:   # Evidence from the sentence the clause translates, where the counts let it pair.
        if not any(word.lower() in COMMANDS for word, _ in _clause_starts_at(origin, "en")):
            continue
        for word, joined_after in _clause_starts_at(sentence, code):
            verb = heads.get(word.lower())
            if not verb or (" " in verb and verb.lower() not in sentence.lower()) or word in found:
                continue
            if joined_after is not None and _has_subject(sentence[:joined_after], code):
                continue   # "O aplicativo pausa e tenta": the joined verb shares the clause's subject.
            found.append(word)
    return found


# Words that open a clause with its subject (articles, demonstratives, subject pronouns): a verb joined after such a
# clause by "e"/"y"/"et" is that subject's, never a command ("L'app se met en pause et réessaie").
SUBJECTS = {
    "es": ("el", "la", "los", "las", "un", "una", "unos", "unas", "este", "esta", "estos", "estas", "ese", "esa", "eso",
           "esto", "él", "ella", "ellos", "ellas", "usted", "su", "sus", "angelo", "blender"),
    "fr": ("le", "la", "les", "l’", "l'", "un", "une", "des", "ce", "cet", "cette", "ces", "il", "elle", "ils", "elles",
           "on", "son", "sa", "ses", "angelo", "blender"),
    "pt": ("o", "a", "os", "as", "um", "uma", "este", "esta", "esse", "essa", "isso", "isto", "ele", "ela", "eles",
           "elas", "você", "seu", "sua", "angelo", "blender"),
}
SUBJECTS["pt-BR"] = SUBJECTS["pt"]


def _sentences(text):
    """``text`` cut after each sentence's end (".", "!", "?" before a space)."""
    return [part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part]


def _has_subject(clause, code):
    """True when the clause before a joining word opens with a subject (``SUBJECTS``), not a verb."""
    start = re.split(r"[.!?:;,]\s+", clause)[-1].strip(" «“\"(¡¿")
    first = re.match(r"[\w’'-]+", start)
    if not first:
        return False
    word = first.group(0).lower()
    return word in SUBJECTS.get(code, ()) or any(word.startswith(prefix) for prefix in ("l’", "l'"))


def _clause_starts_at(text, code):
    """``(word, joined_at)`` for each clause start of ``text`` (a sentence's first word, and the one after "," ";" ":"
    or a joining word): ``joined_at`` is where the joining word before it stands when the clause starts with one alone (no punctuation before it), else None."""
    joins = "|".join(JOINS.get(code, ()))
    starts = []
    for match in re.finditer(r"(?:^|[.!?:;,]\s+|[«“\"(¿¡]\s*)" + (r"(?:(?:" + joins + r")\s+)?" if joins else "")
                             + r"([\w’'-]+)", text):
        starts.append((match.group(1), None))
    if joins:
        for match in re.finditer(r"(?<![\w’'-])(?<![.!?:;,] )(?:" + joins + r")\s+([\w’'-]+)", text):
            if match.start() and text[match.start() - 1] == " " and text[max(0, match.start() - 2)] not in ".!?:;,":
                starts.append((match.group(1), match.start()))
    return starts
