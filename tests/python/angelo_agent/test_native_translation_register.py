# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each catalogue speaks to the person in one form: German "Sie", Spanish "usted", Dutch "je", Chinese "您"...

Dependency-free (no ``bpy``). 2.1.0's German used "Sie" in 1,005 lines and "du" in 60, its Spanish, Dutch and Chinese
were split the same way (UI/UX audit GF-1, 2026-11-26), and every lane's new strings could add either form. Each
language keeps the form its catalogue already used most (``i18n/register.py``, recorded in
``doc/angelo/localization.rst``); a translation with the other form's words fails here, on every branch, and
``validate.check_entry`` refuses it, so ``cli.py check`` names it and ``apply`` / ``adopt`` never take it in (a lane's
"du" string merged at the freeze comes back untranslated, for step 4). Blender's own catalogues, which answer first for
every message they hold, keep the same form: 2.1.0's German had 101 du-imperatives ("Verwende Material", "Deine
Grafikkarte ...") among its infinitives (orchestrator, 2026-11-27: "Sie" everywhere).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))

from i18n import catalogs, languages, po, register, validate  # noqa: E402


class CatalogueRegisterTests(unittest.TestCase):
    def test_every_language_is_classified(self):
        self.assertEqual({language.code for language in languages.LANGUAGES}, set(register.FORMS))

    def test_each_catalogue_keeps_its_form_of_address(self):
        for language in languages.LANGUAGES:
            with self.subTest(language=language.code):
                _, entries = po.read(str(catalogs.catalog_path(language)))
                found = [f"{entry.id[:50]!r} -> {entry.str[:70]!r} ({', '.join(words)})"
                         for entry in entries if not entry.obsolete
                         for words in [register.offending(language.code, entry.str, entry.id)] if words]
                self.assertEqual([], found[:10], f"{len(found)} translation(s) address the person other than "
                                                 f"{register.chosen(language.code)!r}: reword them in that form")


    def test_blenders_catalogues_keep_the_same_form(self):
        for language in languages.LANGUAGES:
            if register.chosen(language.code) is None:
                continue
            with self.subTest(language=language.code):
                _, entries = po.read(ROOT / "locale/po" / f"{language.po}.po")
                found = [f"{entry.key!r} -> {entry.str[:70]!r} ({', '.join(words)})"
                         for entry in entries if entry.str and not entry.obsolete
                         for words in [register.offending(language.code, entry.str, entry.id, descriptions=True)]
                         if words]
                self.assertEqual([], found[:10], f"{len(found)} translations outside the catalogue's register")

    def test_validation_refuses_the_other_form(self):
        german = next(language for language in languages.LANGUAGES if language.code == "de")
        source = po.Entry("Nothing in your scene changes")
        refused = validate.check_entry(german, source, po.Entry(source.id, "In deiner Szene ändert sich nichts"))
        self.assertEqual(["error"], [issue.severity for issue in refused if "addresses" in issue.message])
        kept = validate.check_entry(german, source, po.Entry(source.id, "In Ihrer Szene ändert sich nichts"))
        self.assertEqual([], [issue for issue in kept if issue.severity == "error"])

    def test_bevel_and_detail_instructions_use_usted(self):
        spanish = languages.BY_CODE["es"]
        _, entries = po.read(catalogs.catalog_path(spanish))
        translations = {entry.id: entry.str for entry in entries if not entry.obsolete and not entry.ctxt}
        instructions = (
            ("Edit Bevels does not change it: its other shapes would not follow the new edges. Apply or remove the "
             "shape keys first.", "Aplique o quite"),
            ("Select a mesh to edit its bevels", "Seleccione una malla"),
            ("Select the detail too: a second mesh, besides the active surface", "Seleccione también el detalle"),
            ("Type a width such as 2 mm, 0.5 cm or 0.002", "Escriba un ancho"),
            ("Part of the detail is off the surface. Move it onto the surface or turn off Follow Surface.",
             "Colóquelo en la superficie o desactive"),
        )
        for message, formal in instructions:
            with self.subTest(message=message):
                self.assertIn(formal, translations[message])


class MarkerTests(unittest.TestCase):
    def test_the_other_form_is_found(self):
        cases = {"de": "Wähle deine Datei", "fr": "Tu peux continuer", "es": "Inténtalo de nuevo con tu cuenta",
                 "nl": "Kies uw bestand", "zh": "你的文件", "ru": "Твой файл", "tr": "Senin dosyan", "id": "File kamu",
                 "hi": "तुम यह करो", "pt-BR": "Escolhe o teu ficheiro"}
        for code, text in cases.items():
            with self.subTest(language=code):
                self.assertTrue(register.offending(code, text), text)
        for text in ("Mày chọn tệp này", "Tệp của mày đã lưu", "Chọn lông mày rồi mày lưu lại"):
            self.assertTrue(register.offending("vi", text), text)
        for text in ("Euer Team teilt diese Szene", "Wählt eure Dateien", "Angelo zeigt euch den Fortschritt"):
            self.assertTrue(register.offending("de", text), text)   # The plural informal is informal too.
        for text in ("Teuer", "Das Feuer", "Steuerung"):
            self.assertEqual([], register.offending("de", text), text)

    def test_vietnamese_compounds_with_may_are_not_the_pronoun(self):
        """"mày" in "lông mày" (eyebrow) is not the informal "you" (face-rig's "Left brow", 2.2.0)."""
        for text in ("Lông mày trái", "Lông mày phải", "Chân mày", "Mặt mày", "Mày mò cài đặt", "Bậc mày râu",
                     "Điểm đánh dấu lông mày và mắt"):
            self.assertEqual([], register.offending("vi", text), text)

    def test_lookalikes_of_the_other_form_are_not_flagged(self):
        """Words that read as the other form's pronoun but are not: French "Ton" (tone), "ta" (a language code),
        "qu'il tienne" (tenir); Turkish "Sen" (the "thou" unit); Chinese 迷你 ("mini") (Blender's catalogues, 2.2.0)."""
        for code, text in [("fr", "Ton"), ("fr", "Ton de la courbe"), ("fr", "un ton plus clair"), ("fr", "Locale code: ta. Progrès"),
                 ("fr", "Redimensionner le texte pour qu’il tienne dans la boîte"), ("tr", "Sen"), ("tr", "Kare Sen"),
                 ("tr", "Kübik Sen"), ("zh", "迷你坐标轴尺寸"), ("zh-TW", "迷你軸類型"),
                 ("de", "Entpackt nach {dir}"), ("nl", "Revisionsync: {u} ongewijzigd")]:
            with self.subTest(language=code, text=text):
                self.assertEqual([], register.offending(code, text))
        for code, text in [("fr", "Ouvre ton fichier"), ("fr", "Choisis ta scène"), ("fr", "tes réglages sont prêts"),
                           ("fr", "C’est la tienne"), ("tr", "Sen bunu seçtin"), ("tr", "bunu sen seçtin"),
                           ("tr", "Senin sahnen hazır"), ("zh", "你的场景")]:
            with self.subTest(language=code, text=text):
                self.assertTrue(register.offending(code, text))

    def test_the_chosen_form_and_lookalikes_pass(self):
        cases = {"de": "Wählen Sie Ihre Datei; Duplikat, Dirigent", "fr": "Vous pouvez continuer ; tutoriel",
                 "es": "Usa la GPU si hay una. Elija su archivo",   # "Usa" is also "it uses": a tooltip's verb
                 "nl": "Kies je bestand; urenlang", "zh": "您的文件", "hi": "तूलिका पास", "sv": "Välj din fil",
                 "it": "Scegli il tuo file", "ru": "Выберите ваш файл", "pt-BR": "Escolha o seu arquivo"}
        for code, text in cases.items():
            with self.subTest(language=code):
                self.assertEqual([], register.offending(code, text), text)

    def test_languages_without_the_distinction_are_never_flagged(self):
        for code in ("ar", "ja", "ko", "th"):
            self.assertIsNone(register.chosen(code))
            self.assertEqual([], register.offending(code, "anything at all"))

    def test_french_contracted_pronouns_keep_the_elision_boundary(self):
        for text, marker in (("Ce fichier t’appartient", "t’"), ("On ne t'entend plus", "t'"),
                             ("La confirmation t’aide à poursuivre", "t’")):
            with self.subTest(text=text):
                self.assertEqual([marker], register.offending("fr", text))
        for text in ("L’outil fonctionne", "Ce n’est pas prêt", "Le résultat vous appartient", "La lettre t’ est citée"):
            with self.subTest(text=text):
                self.assertEqual([], register.offending("fr", text))

    def test_validation_rejects_the_newly_recognized_pronouns(self):
        for code, english, text in (("de", "I show you the file", "Ich zeige dir die Datei"),
                                    ("fr", "The service listens to you", "Le service t'écoute")):
            with self.subTest(code=code):
                source = po.Entry(english)
                issues = validate.check_entry(languages.BY_CODE[code], source, po.Entry(english, text))
                self.assertEqual(["error"], [issue.severity for issue in issues if "addresses" in issue.message])


class FormsWithoutAPronounTests(unittest.TestCase):
    """2.2.0 (orchestrator, 11-28): the export lane's "make them local first" read "hazlos" / "rends-les" / "torna-os" /
    "verschiebe" and Pose Body's Spanish "Elige", none with a pronoun, so the pronoun markers missed them."""

    def test_a_familiar_imperative_after_a_colon_or_with_a_plural_pronoun(self):
        for code, text in [("es", "…no puede prepararlos: hazlos locales primero"), ("es", "Escríbelas abajo"),
                           ("fr", "…ne peut pas les préparer : rends-les locaux d'abord"), ("fr", "déplace-le ou renomme-le"),
                           ("de", "…fehlen im Export: blende sie zuerst ein"), ("de", "…: verschiebe oder benenne ihn um"),
                           ("es", "donde puedes restaurarlo"), ("es", "cuando quieras"), ("es", "Los cambios que hagas")]:
            with self.subTest(language=code, text=text):
                self.assertTrue(register.offending(code, text))
        for code, text in [("es", "hágalos locales primero"), ("es", "Escríbalas abajo"), ("fr", "rendez-les locaux"),
                           ("fr", "Rendez-vous"), ("fr", "allons-y"), ("de", "Blende"), ("de", "Text: Blende 2.8"),
                           ("es", "Ángulo de haces"), ("es", "los cierres inesperados"), ("es", "las selecciones")]:
            with self.subTest(language=code, text=text):
                self.assertEqual([], register.offending(code, text))

    def test_a_command_written_as_the_third_person_needs_the_source(self):
        """"Elige" is "choose" and "chooses": the English source says which; a tooltip may describe its operator in the
        third person ("Agrega las imágenes" for "Add images"), so only a verb only the person does counts."""
        for code, english, text in [("es", "Choose where a hand should go", "Elige adónde debe ir una mano"),
                                    ("es", "That folder holds keys. Choose a project folder", "Contiene claves. Elige una carpeta"),
                                    ("pt-BR", "Pick a reference image", "Escolhe uma imagem de referência"),
                                    ("fr", "Click the card", "Clique sur la carte")]:
            with self.subTest(language=code, text=text):
                self.assertEqual([], register.offending(code, text))
                self.assertTrue(register.offending(code, text, english))
        for code, english, text in [("es", "Chooses the format", "Elige el formato"),
                                    ("es", "Add images as individual strips", "Agrega las imágenes como clips"),
                                    ("pt", "You choose the project's folder", "Escolhe a pasta do projeto"),
                                    ("es", "Choose where a hand should go", "Elija adónde debe ir una mano")]:
            with self.subTest(language=code, text=text):
                self.assertEqual([], register.offending(code, text, english))

    def test_validation_reads_the_source(self):
        spanish = next(language for language in languages.LANGUAGES if language.code == "es")
        source = po.Entry("Choose a flow to run")
        refused = validate.check_entry(spanish, source, po.Entry(source.id, "Elige un flujo para ejecutar"))
        self.assertEqual(["error"], [issue.severity for issue in refused if "addresses" in issue.message])


class ClauseStartTests(unittest.TestCase):
    """A command can start any clause, not only a sentence: "…, dann versuche es erneut", "y vuelve", "puis réessaie",
    "e tenta" (native-autorig r19, 2.2.0). A first person ("Ich verstehe und bestätige") or a third person after its
    subject ("O Angelo abre o ficheiro e faz uma cópia") is not one."""

    def test_a_familiar_command_after_a_comma_or_joining_word(self):
        for code, text in [("de", "Es schlug fehl, dann versuche es erneut"), ("de", "Kaufe es und füge es hinzu"),
                           ("es", "Ciérrelo y vuelve a intentarlo")]:
            with self.subTest(language=code, text=text):
                self.assertTrue(register.offending(code, text))
        for code, english, text in [("es", "It is too small; drag a larger one", "Es pequeña; arrastra una más grande"),
                                    ("fr", "Close it, then try again", "Fermez-le puis réessaie"),
                                    ("pt", "Close it and try again", "Feche-o e tenta de novo"),
                                    ("pt-BR", "Close it and try again", "Feche-o e tenta de novo")]:
            with self.subTest(language=code, text=text):
                self.assertTrue(register.offending(code, text, english))

    def test_the_speaker_or_a_subject_is_not_a_command(self):
        for code, english, text in [("de", "I understand and confirm this policy", "Ich verstehe und bestätige diese Richtlinie"),
                                    ("pt", "Angelo opens the file and makes a copy", "O Angelo abre o ficheiro e faz uma cópia"),
                                    ("es", "It opens the file and looks at it", "Abre el archivo y mira su contenido"),
                                    ("fr", "Close it, then try again", "Fermez-le puis réessayez")]:
            with self.subTest(language=code, text=text):
                self.assertEqual([], register.offending(code, text, english))


class ClauseLocalTests(unittest.TestCase):
    """2.2.0 review SHOULD 3: the evidence is the sentence a clause translates, and a verb joined to a clause with its
    own subject is that subject's; the German first person counts in its own sentence; "¡"/"¿" open a clause; the
    Italian courtesy imperative counts without "Lei"; Blender's imperative tooltips are descriptions."""

    def test_a_joined_verb_keeps_its_clause_subject(self):
        for code, text, english in (
                ("pt-BR", "Clique para pausar. O aplicativo pausa e tenta de novo.",
                 "Click to pause. The app pauses and tries again."),
                ("es", "Pulse Pausa. La aplicación se detiene e intenta de nuevo.",
                 "Press Pause. The app stops and tries again."),
                ("fr", "Cliquez sur Pause. L’app s’arrête et réessaie.", "Click Pause. The app stops and retries.")):
            with self.subTest(code=code):
                self.assertEqual([], register.offending(code, text, english))

    def test_a_command_joined_to_a_command_still_counts(self):
        self.assertEqual(["tenta"], register.offending("pt-BR", "Clique em Pausar e tenta de novo.",
                                                       "Click Pause, then try again."))

    def test_the_evidence_is_the_sentence_it_translates(self):
        """Two sentences each way: only the second English one is a description, so its "Elige" is the third person."""
        self.assertEqual([], register.offending("es", "Pulse Aceptar. Elige el mejor modo.",
                                                "Press OK. Chooses the best mode."))
        self.assertEqual(["Elige"], register.offending("es", "Elige el modo. Angelo lo aplica.",
                                                       "Choose the mode. Angelo applies it."))

    def test_the_german_first_person_counts_in_its_sentence_only(self):
        self.assertEqual(["Öffne"], register.offending("de", "Ich stimme zu. Öffne die Datei"))
        self.assertEqual([], register.offending("de", "Ich verstehe und bestätige"))

    def test_a_first_person_verb_does_not_excuse_a_familiar_pronoun(self):
        self.assertEqual(["dir"], register.offending("de", "Ich zeige dir die Datei"))
        self.assertEqual(["deine", "euch"], register.offending(
            "de", "Ich öffne deine Datei und speichere sie für euch."))
        self.assertEqual([], register.offending("de", "Ich öffne Ihre Datei und speichere sie für Sie."))

    def test_inverted_marks_open_a_clause(self):
        self.assertEqual(["Haz"], register.offending("es", "¡Haz clic aquí!"))

    def test_the_italian_courtesy_imperative_counts_alone(self):
        self.assertEqual(["Scelga"], register.offending("it", "Scelga un file"))
        for text in ("Scegli un file", "Controlli superati", "Lascia che Angelo legga le cartelle e scriva le note"):
            with self.subTest(text=text):
                self.assertEqual([], register.offending("it", text))

    def test_descriptions_never_count_the_ambiguous_verbs(self):
        self.assertEqual(["Intenta"], register.offending("es", "Intenta mantener la forma", "Try to keep the shape"))
        self.assertEqual([], register.offending("es", "Intenta mantener la forma", "Try to keep the shape",
                                                descriptions=True))

if __name__ == "__main__":
    unittest.main()
