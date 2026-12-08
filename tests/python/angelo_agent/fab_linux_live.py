# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live check of Fab's Linux browser owners against the installed Chrome, outside Blender (not a host test).

Run on a Linux desktop session (X11, or Wayland with XWayland) as the person, with the system Python 3.9+:
``python3 tests/python/angelo_agent/fab_linux_live.py [managed|manual|all]``. It opens Fab signed out (no account,
no download), searches public listings, takes the manual sign-in window to the front, drains with a retained
profile, reopens it managed and purges it, printing each step's time and outcome. ``download`` runs the selected
download's file owners (fab_browser_selected's calls: a private landing, Chrome's download events, a sealed
completed-file lease, retire, removal) on a small public glTF sample instead of a Fab listing, which needs an account. A step that refuses prints the
refusal code and reason and the script exits 1. Nothing here signs in; the person's own browser is never touched.
"""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import fab_browser_connection as connection  # noqa: E402
from angelo_agent import fab_browser_platform as platform_owner  # noqa: E402
from angelo_agent.fab_browser_process import BrowserUnavailable, chrome_program  # noqa: E402


OPEN = []   # The connection a refused step leaves open, closed (purged) before exiting, as Angelo's host does.


def step(name, action):
    start = time.monotonic()
    try:
        result = action()
    except BrowserUnavailable as error:
        print(json.dumps(dict(step=name, ok=False, code=error.code, reason=error.reason,
                              seconds=round(time.monotonic() - start, 3))), flush=True)
        for owner in [getattr(error, 'owner', None)] + OPEN[::-1]:
            if owner is None:
                continue
            try:
                owner.close()
                break
            except BaseException as cleanup:
                print(json.dumps(dict(step=name + ':cleanup', ok=False, code=getattr(cleanup, 'code', None),
                                      reason=getattr(cleanup, 'reason', None))))
        sys.exit(1)
    print(json.dumps(dict(step=name, ok=True, seconds=round(time.monotonic() - start, 3),
                          result=result if isinstance(result, (dict, list, str, int, type(None))) else
                          type(result).__name__), default=str), flush=True)
    return result


def managed():
    owner = step('open_managed', lambda: connection.create_owned_connection(resume=False))
    OPEN[:] = [owner]
    results = step('public_search', lambda: owner.public_search('wooden chair', limit=4))
    step('search_count', lambda: len(results or []))
    step('close_purge', lambda: owner.close())


PUBLIC_GLB = ('https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/main/Models/Box/glTF-Binary/'
              'Box.glb')


def download():
    from angelo_agent.fab_browser_download import SelectedDownload
    from angelo_agent.fab_browser_download_file import Landing, CompletedFile
    owner = step('open_managed', lambda: connection.create_owned_connection(resume=False))
    OPEN[:] = [owner]
    browser = owner._browser
    frame = browser.call('Page.getFrameTree', session=owner._session)['frameTree']['frame']['id']
    tracker = SelectedDownload(frame, 'Box.glb', maximum_bytes=1 << 20)
    landing = step('landing', lambda: Landing())
    owner._download_landing, owner._download_cleanup = landing, (landing, None)
    browser._set_download_sink(tracker.accept)
    owner._download_tracker = tracker

    def transfer():
        browser.call('Browser.setDownloadBehavior', {'behavior': 'allowAndName', 'downloadPath': str(landing.path),
                                                      'eventsEnabled': True}, seconds=2)
        browser.call('Page.navigate', {'url': PUBLIC_GLB}, session=owner._session)   # Becomes a download.
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            observed = browser._poll_selected_download(tracker, seconds=1)
            if observed.state in ('completed', 'canceled'):
                break
        browser.call('Browser.setDownloadBehavior', {'behavior': 'deny', 'eventsEnabled': True}, seconds=2)
        return observed
    observed = step('download', lambda: transfer().state)
    observed = tracker.observation()

    def sealed():
        file = CompletedFile(landing, observed.guid, observed, lambda: None)
        data = b''.join(file.chunks())
        file.retire()
        tracker.retire()
        return dict(size=file.size, glb=data[:4] == b'glTF', name_is_guid=observed.guid is not None)
    step('completed_file', sealed)
    step('close_purge', lambda: owner.close())
    step('landing_removed', lambda: landing.path is None)


def manual():
    owner = step('open_manual', lambda: connection.create_owned_connection(resume=False, login_mode='manual'))
    OPEN[:] = [owner]
    step('begin_login', lambda: owner.begin_login())
    step('acknowledge', lambda: owner.acknowledge_user_login(completed=True))
    managed_owner = step('finish_manual_login', lambda: owner.finish_manual_login())
    OPEN[:] = [managed_owner]
    step('resumed_search', lambda: len(managed_owner.public_search('stone', limit=4) or []))
    step('close_purge', lambda: managed_owner.close())


if __name__ == '__main__':
    print(json.dumps(dict(platform=platform_owner._platform_name(), chrome=chrome_program())), flush=True)
    which = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if which in ('managed', 'all'):
        managed()
    if which in ('manual', 'all'):
        manual()
    if which in ('download', 'all'):
        download()
