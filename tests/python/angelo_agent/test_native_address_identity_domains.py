# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Occurrence proofs and the domain contracts at the add-on boundary."""

import suite_isolation  # noqa: F401  First: never use a real provider login.

from dataclasses import replace
from pathlib import Path
import unittest

from address_identity_audited import Proof, check_proofs
from test_native_address_identity import check_sites, planted


class SiteProofs(unittest.TestCase):
    def test_identical_statements_need_separate_proofs(self):
        rows = planted({"duplicate": """
            saved = []
            def retain(obj):
                saved.append(obj.as_pointer())
                saved.append(obj.as_pointer())
        """})
        self.assertEqual([(Path(row.site.file).name, row.site.line, row.site.column, row.site.occurrence)
                          for row in rows], [("duplicate.py", 3, 5, 1), ("duplicate.py", 4, 5, 2)])

        def proof(row):
            return Proof(row.site, row.scope, row.kind, row.detail, row.statement,
                         "Synthetic proof for the test of the one-occurrence audit matching rule.")
        first, second = map(proof, rows)
        self.assertEqual(check_proofs(rows, [first]), ["unaudited " + rows[1].display()])
        self.assertEqual(check_proofs(rows, [first, second]), [])
        self.assertEqual(check_proofs(rows, [first, first, second]),
                         ["duplicate proof claim at " + first.site.location()])
        self.assertEqual(check_proofs(rows, [first, replace(second, statement="changed")]),
                         ["changed occurrence at " + second.site.location()])

    def test_module_and_shared_entry_points_are_read(self):
        rows = planted({"launch": """
            from _bpy import _angelo_stage
            cache = {"current": _angelo_stage.session_uid_last()}
        """}, {"_console_angelo_sample": """
            import bpy
            pointer = bpy.context.window.as_pointer()
            uid = bpy.context.window.session_uid
        """})
        self.assertEqual([(Path(row.site.file).name, row.scope, row.site.line, row.kind) for row in rows],
                         [("_console_angelo_sample.py", "<module>", 2, "stored")])


class ProducerDomains(unittest.TestCase):
    check = check_sites

    def test_identity_can_enter_through_dynamic_and_package_lookups(self):
        self.check({
            "identity": """
                def read(owner):
                    field = getattr(owner, "as_" "pointer")
                    return field()
            """,
            "namespace_lookup": """
                import sys
                find = sys.modules.get
            """,
            "select": """
                def first(values):
                    return values[0]
            """,
            "registration": """
                from namespace_lookup import find
                from select import first
                recorded = []
                def keep(owner):
                    module = find("identity")
                    recorded.append(first([module.read(owner)]))  # expect stored
            """,
            "panel": """
                import angelo_agent as package
                def check(owner):
                    return package.identity.read(owner) == owner.session_uid  # expect mixed
            """,
        })

    def test_dotted_getattr_can_follow_a_module_shim(self):
        self.check({
            "vendor.reader": """
                def read(owner):
                    return owner.as_pointer()
            """,
            "provider.module": """
                import sys
                import vendor
                sys.modules[__name__] = vendor
            """,
            "consumer": """
                import provider
                saved = []
                def retain(owner):
                    module = getattr(provider, "module.reader")
                    saved.append(module.read(owner))  # expect stored
            """,
        })

    def test_native_rows_preserve_address_id_uid_and_flag_fields(self):
        self.check({"native": """
            from _bpy import _angelo_jobs as jobs, _angelo_stage as stage

            def buttons(window):
                read = jobs.button_arming
                rows = read()
                again = rows
                for entry in again:
                    alias = entry
                    address, _text, armed, *_rect = alias
                    if armed and address == window.session_uid:  # expect mixed
                        return True

            def correct_buttons(window):
                rows = jobs.region_buttons()
                return [r[2] for r in rows if r[0] == window.as_pointer()]

            def link_targets(blocks, wanted):
                native_rows = stage.links(blocks)
                alias = native_rows
                return [target for owner, holder, target, flags in alias
                        if flags and target.session_uid == wanted.session_uid]

            def native_uid(window):
                stamp = stage.session_uid_last()
                return stamp == window.as_pointer()  # expect mixed

            def native_uid_clean(window):
                stamp = stage.session_uid_last()
                return stamp == window.session_uid

            def guard_rows(window):
                rows = jobs.popup_button_guards()
                return [r["text"] for r in rows if r.get("window") == window.session_uid]  # expect mixed

            def guard_rows_clean(window):
                rows = jobs.popup_button_guards()
                return [r["armed"] for r in rows if r.get("window") == window.as_pointer()]
        """})

    def test_records_use_lexical_names_and_reaching_writes(self):
        self.check({"records": """
            def address_record(area, candidates):
                record = {"area": area.as_pointer()}
                first = record
                second = first
                return next(a for a in candidates if a.session_uid == second["area"])  # expect mixed

            def session_record(area, candidates):
                record = {"area": area.session_uid}
                first = record
                second = first
                return next(a for a in candidates if a.session_uid == second.get("area"))

            def shadowed(area, candidates):
                record = {"area": area.as_pointer()}
                def compare(record):
                    return record["area"] == area.session_uid
                return compare({"area": candidates[0].session_uid})

            def rebound(area):
                key = area.as_pointer()
                key = area.session_uid
                return key == area.session_uid

            def selected_on_a_branch(area, flagged):
                if flagged:
                    key = area.as_pointer()
                else:
                    key = area.session_uid
                return key == area.session_uid  # expect mixed

            held = None
            def keep(area):
                global held
                held = area.as_pointer()  # expect stored
            def find(areas):
                return next(a for a in areas if a.session_uid == held)  # expect mixed
        """})

    def test_table_and_bound_lookup_aliases_use_the_producers_key_layout(self):
        self.check({"table": """
            from angelo_agent import chat_view, flow_menu, preview_preparing, top_bar_fit

            def scroll(area, session):
                first = (area.as_pointer(), session)
                second = first
                third = second
                table = chat_view._scroll
                lookup = table.get
                return lookup(third)  # expect lookup

            def other_tables(area, window, region):
                _ = chat_view._views[area.as_pointer()]  # expect lookup
                _ = top_bar_fit.widths.get(window.as_pointer())  # expect lookup
                _ = region.as_pointer() in preview_preparing.shown  # expect lookup
                return window.as_pointer() == flow_menu._open["window"]  # expect mixed

            def correct_tables(area, window, region, session):
                table = chat_view._scroll
                _ = table.get((area.session_uid, session))
                _ = chat_view._views[area.session_uid]
                _ = top_bar_fit.widths.get(window.session_uid)
                _ = region.session_uid in preview_preparing.shown
                return window.session_uid == flow_menu._open["window"]

            def independent_local_table(area):
                table = {area.as_pointer(): "marker"}
                return table.get(area.as_pointer())
        """})

    def test_declared_keyword_parameters_and_wrappers(self):
        self.check({"keywords": """
            import bpy
            from angelo_live_windows import find
            from angelo_agent.grant_hints import show

            def relay(*, payload):
                return payload

            def rejected(manager, window, area):
                key = relay(payload=area.as_pointer())
                operation = bpy.ops.angelo.studio_url
                options = {"area_pointer": str(key)}
                operation(**options)  # expect argument
                lookup = find
                address = window.as_pointer()
                lookup(manager=manager, uid=address)  # expect argument
                show(window_uid=window.as_pointer(), rect=())  # expect argument

            def accepted(manager, window, area, unrelated):
                key = relay(payload=area.session_uid)
                bpy.ops.angelo.studio_url(area_pointer=str(key))
                find(manager, uid=window.session_uid)
                show(rect=(), window_uid=window.session_uid)
                unrelated(area_pointer=area.as_pointer())
        """})


if __name__ == "__main__":
    unittest.main()
