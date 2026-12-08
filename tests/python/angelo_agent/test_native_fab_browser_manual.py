# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Explicit ordinary-browser capability/lifetime fixtures. No browser, auth, native signal or network."""
import suite_isolation  # noqa: F401
from contextlib import contextmanager
import os,sys,tempfile,threading,signal
from pathlib import Path
import unittest
from unittest.mock import patch
from fab_fake_clock import FakeClock
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'scripts/addons_core'))
import host_test_policy  # noqa: E402
import fab_posix_facts  # noqa: E402  The POSIX owners: macOS and Linux (fab_posix_facts).
fab_posix_facts.require_posix()
setUpModule, tearDownModule = fab_posix_facts.module_fixture()
from angelo_agent import fab_browser_process as process,fab_browser_profile as profile,private_roots
from angelo_agent import fab_browser_ownership as ownership
from angelo_agent.fab_browser_ownership import ProcessOwner,OwnershipUnavailable
# A short real folder: macOS's /private/tmp (Chrome's profile socket paths are length-limited); elsewhere the
# platform's own temporary folder (there is no /private on Linux or Windows).
SHORT_TMP = '/private/tmp' if sys.platform == 'darwin' else None
# The macOS running check (refuse_running) has its own suites (test_native_fab_chromium_macos,
# test_native_fab_unverified_leader): its stand-in leader is never a running Chrome, so launch() stubs it.
PID=100000001

class ManualBrowserTests(unittest.TestCase):
 @contextmanager
 def launch(self,manual,*,leased=False,observe=None):
  with tempfile.TemporaryDirectory(dir=SHORT_TMP)as name:
   root=Path(name);program=root/'Fixture.app/Contents/MacOS/Chrome';program.parent.mkdir(parents=True);program.write_bytes(b'fixture-not-executed')
   row=dict(pid=PID,parent=os.getpid(),group=PID,start='fixture-start',program=str(program),zombie=False)
   if manual:leased=True
   store=None;browser=None;calls=[]
   def spawn(program,args,env,**kwargs):calls.append((program,args,env,kwargs));return PID
   with (patch.object(ownership,'process',return_value=row),
         patch.object(private_roots,'scratch_root',return_value=root/'scratch'),
         patch.object(profile,'snapshot',return_value={}),
         patch.object(process,'process',side_effect=observe or (lambda pid,deadline:row)),
         patch.object(process.os,'posix_spawn',side_effect=spawn),
         patch.object(process,'refuse_running',return_value=None),
         patch.object(ProcessOwner,'drain',return_value=None) as managed_drain,
         patch('angelo_agent.fab_browser_manual_close.drain_manual',return_value=None) as manual_drain,
         patch('angelo_agent.fab_browser_manual_close.retire_singletons',return_value=None),
         patch.object(process.os,'waitpid',return_value=(PID,0)),
         patch.object(process.BrowserProcess,'_record',return_value=None)):
    drain=manual_drain if manual else managed_drain
    (root/'scratch').mkdir(mode=0o700)   # Private, as scratch_root makes it: a 0755 store refuses.
    if leased:store=profile.ProfileStore(root/'connections',scratch=root/'scratch');lease=store.create()
    else:lease=None
    try:
     browser=process.BrowserProcess(program=str(program),profile_lease=lease,manual_login=manual)
     yield browser,calls,drain,store
    finally:
     drain.side_effect=None
     if browser is not None:
      browser.close()
     if store is not None and store._binding()is not None:
      pending=store.resume();pending.cancel_pending(str(program))
   private_roots.prune()
 def test_the_constructor_pins_its_spawned_leader(self):
  # Behavioural pin of the wiring (break-it review, part 2, NIT-4): BrowserProcess.__init__ proves its own child.
  for manual in (False,True):
   with self.subTest(manual=manual),self.launch(manual)as(browser,_calls,_drain,_store):
    self.assertIsNotNone(browser._leader_identity)
    self.assertEqual(browser._owner.spawned,browser._leader_identity);self.assertEqual(browser._owner.proven.get(PID),browser._leader_identity)
 def test_the_constructor_refuses_a_scratch_root_the_path_walk_refuses(self):
  from angelo_agent import private_io
  refused=private_io.PrivatePathRefused('LINK','/modeled/scratch')
  with patch.object(process.private_roots,'scratch_root',side_effect=refused),patch.object(process.os,'posix_spawn')as spawn:
   with self.assertRaises(process.BrowserUnavailable)as caught:process.BrowserProcess(program='/Applications/Fixture.app/Contents/MacOS/Chrome')
  self.assertEqual(caught.exception.code,'PROFILE_ROOT');spawn.assert_not_called()
 def test_a_start_failure_keeps_its_own_code_when_cleanup_succeeds(self):
  # A closed first failure stays the code (NIT-2: a refusal became START_FAILED); a raw one is START_FAILED.
  def raw(pid,deadline):raise OSError('modeled')
  for manual,refusal,observe,code in ((True,'CHROME_UNVERIFIED',None,'CHROME_UNVERIFIED'),(False,None,raw,'START_FAILED')):
   with self.subTest(code=code),patch.object(process,'program_refusal',return_value=refusal):
    with self.assertRaises(process.BrowserUnavailable)as caught:
     with self.launch(manual,observe=observe):pass
    self.assertEqual(caught.exception.code,code)
 def test_explicit_manual_has_no_cdp_flag_or_descriptors_and_opens_normal_fab_url(self):
  with self.launch(True)as(browser,calls,drain,store):
   self.assertIsNone(browser._read);self.assertIsNone(browser._write)
   args=calls[0][1];actions=calls[0][3]['file_actions']
   self.assertEqual(args[2:],['--no-first-run','--no-default-browser-check','--new-window','--allow-browser-signin=false','https://www.fab.com/'])
   self.assertFalse(any(value.startswith('--remote-debugging')for value in args))
   self.assertEqual([action[2]for action in actions],[0,1,2])
   self.assertTrue(any(value.startswith('--user-data-dir=')for value in args))
 def test_default_managed_launch_recipe_and_pipe_capability_are_preserved(self):
  with self.launch(False)as(browser,calls,drain,store):
   self.assertIsNotNone(browser._read);self.assertIsNotNone(browser._write)
   args=calls[0][1];actions=calls[0][3]['file_actions']
   self.assertEqual(args[-1],'about:blank');self.assertEqual(args.count('--remote-debugging-pipe'),1)
   self.assertEqual([action[2]for action in actions],[3,4,0,1,2])
 def test_manual_rpc_refuses_before_io_or_stop_inspection(self):
  browser=process.BrowserProcess.__new__(process.BrowserProcess);browser._lock=threading.RLock();browser._manual_login=True
  with patch.object(process.os,'write')as write,patch.object(process.os,'read')as read,self.assertRaisesRegex(process.BrowserUnavailable,'MANUAL_BROWSER_NO_RPC'):
   browser.call('Runtime.evaluate',{'expression':'1'})
  write.assert_not_called();read.assert_not_called()
 def test_manual_done_retains_only_after_graceful_same_owner_drain_and_normal_exit(self):
  with self.launch(True,leased=True)as(browser,calls,drain,store):
   path=browser.profile;identity=browser._profile_lease.identity
   browser.close(retain_profile=True)
   drain.assert_called_once_with(browser,retain=True)
   self.assertTrue(browser._manual_graceful_drained);self.assertTrue(path.exists());self.assertEqual(store._binding()['state'],'retained')
   resumed=store.resume();self.assertEqual(resumed.identity,identity);resumed.cancel_pending(calls[0][0])
 def test_manual_nonzero_or_signaled_exit_never_publishes_retained_profile(self):
  with self.launch(True,leased=True)as(browser,calls,drain,store):
   path=browser.profile
   with patch.object(process.os,'waitpid',return_value=(PID,9)),self.assertRaises(process.BrowserUnavailable)as caught:
    browser.close(retain_profile=True)
   self.assertEqual(caught.exception.reason,'MANUAL_NONZERO_EXIT')
   self.assertFalse(browser._manual_graceful_drained);self.assertEqual(store._binding()['state'],'pending');self.assertTrue(path.exists())
 def test_managed_retention_requires_passive_drain_and_clean_exit(self):
  for status in (0,9):
   with self.subTest(status=status),self.launch(False,leased=True)as(browser,calls,forced_drain,store):
    with (patch.object(browser, 'call', side_effect=process.BrowserUnavailable('CLOSED')) as request,
          patch.object(browser._owner, 'wait_for_exit') as passive, patch('os.kill') as kill,
          patch.object(process.os, 'waitpid', return_value=(PID, status))):
     if status==0:
      browser.close(retain_profile=True)
     else:
      with self.assertRaises(process.BrowserUnavailable) as caught:browser.close(retain_profile=True)
      self.assertEqual(caught.exception.reason,'MANAGED_NONZERO_EXIT')
     request.assert_called_once_with('Browser.close',seconds=2)
     passive.assert_called_once()
     forced_drain.assert_not_called();kill.assert_not_called()
    self.assertEqual(store._binding()['state'],'retained' if status==0 else 'pending')
 def test_nonzero_exit_cannot_be_retried_into_retained_state_without_new_native_proof(self):
  with self.launch(True,leased=True)as(browser,calls,drain,store):
   with patch.object(process.os,'waitpid',return_value=(PID,9)),self.assertRaises(process.BrowserUnavailable):
    browser.close(retain_profile=True)
   self.assertIsNone(browser._pid)
   with patch.object(process.os,'waitpid')as wait,self.assertRaisesRegex(process.BrowserUnavailable,'MANUAL_GRACEFUL_CLOSE_UNPROVED'):
    browser.close(retain_profile=True)
   wait.assert_not_called();self.assertEqual(drain.call_count,1);self.assertEqual(store._binding()['state'],'pending')
 def test_unproved_graceful_drain_retains_owner_and_pending_binding(self):
  with self.launch(True,leased=True)as(browser,calls,drain,store):
   drain.side_effect=OwnershipUnavailable('Browser processes did not drain')
   with self.assertRaises(process.BrowserUnavailable)as caught:browser.close(retain_profile=True)
   self.assertIs(caught.exception.owner,browser);self.assertEqual(store._binding()['state'],'pending')
   self.assertTrue(browser.profile.exists())
 def test_invalid_mode_rejected_before_native_resources(self):
  with patch.object(process,'_pipe')as pipe,patch.object(process.os,'posix_spawn')as spawn:
   for mode in('manual',None,1):
    with self.assertRaisesRegex(process.BrowserUnavailable,'LOGIN_MODE_INVALID'):process.BrowserProcess(manual_login=mode)
   pipe.assert_not_called();spawn.assert_not_called()

 def test_unleased_manual_refuses_before_any_native_acquisition(self):
  with patch.object(process,'_pipe')as pipe,patch.object(process.os,'posix_spawn')as spawn,self.assertRaisesRegex(process.BrowserUnavailable,'MANUAL_PROFILE_LEASE_REQUIRED'):
   process.BrowserProcess(manual_login=True)
  pipe.assert_not_called();spawn.assert_not_called()

 def owner(self,*,proven=True):
  row=dict(pid=41,parent=os.getpid(),group=41,start='1795692750000000',program='/Applications/Fixture.app/Contents/MacOS/Chrome',zombie=False)
  owner=ProcessOwner(41,row['program'],'/private/owned-profile')
  if proven:self.assertTrue(owner.pin_spawned(row))
  return owner,row

 def test_startup_needs_a_positive_pin_in_both_modes(self):
  def unreadable(pid,deadline):
   raise OwnershipUnavailable('Browser helper inspection unknown')
  for manual in (False,True):
   for observe in (lambda pid,deadline:None, unreadable):
    with self.subTest(manual=manual,observe=observe),patch('os.kill')as kill:
     with self.assertRaisesRegex(process.BrowserUnavailable,'START_FAILED'):
      with self.launch(manual,observe=observe):self.fail('Published an unpinned browser')
     kill.assert_not_called()

 def test_failed_start_keeps_exited_child_unreaped_until_the_profile_helper_exits(self):
  with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
   root = Path(name)
   program = root / 'Fixture.app/Contents/MacOS/Chrome'
   program.parent.mkdir(parents=True)
   program.touch()
   store = profile.ProfileStore(root / 'connections', scratch=root / 'scratch')
   lease = store.create()
   binding = store._binding()
   helper = PID + 1
   rows = {
    PID: dict(pid=PID, parent=os.getpid(), group=PID, start='1000000', program='', zombie=True),
    helper: dict(pid=helper, parent=1, group=helper, start='1000001', program=str(program), zombie=False),
   }
   helper_args = f'{program} --user-data-dir={lease.path}'
   unreadable = OwnershipUnavailable('Browser helper inspection unknown')
   with (patch.object(profile, 'snapshot', return_value={}),
         patch.object(process, 'process', side_effect=unreadable),
         patch.object(process.os, 'posix_spawn', return_value=PID),
         patch.object(process.BrowserProcess, '_record'),
         patch.object(ownership, 'time', FakeClock()),
         patch.object(ownership, 'snapshot', side_effect=lambda deadline: dict(rows)) as snapshot,
         patch.object(ownership, 'process', side_effect=lambda pid, deadline: rows.get(pid)),
         patch.object(ownership, 'arguments_text', side_effect=lambda pids, deadline: {p: helper_args for p in pids}),
         patch.object(process.os, 'kill') as kill,
         patch.object(process.os, 'waitpid', return_value=(PID, 1 << 8)) as reap):
    with self.assertRaises(process.BrowserUnavailable) as caught:
     process.BrowserProcess(program=program, profile_lease=lease)
    # The first failure stays the cause (fab_browser_cause.kept_cause); why the cleanup is unproved rides along.
    self.assertEqual((caught.exception.code, caught.exception.reason), ('START_FAILED', 'HELPER_UNREADABLE'))
    self.assertEqual(caught.exception.cleanup_reason, 'HELPERS_SURVIVED')
    browser = caught.exception.owner
    self.assertIs(lease._browser, browser)
    self.assertIsNone(browser._owner.spawned)
    self.assertEqual(browser._pid, PID)
    self.assertEqual(store._binding(), binding)
    self.assertTrue(lease.path.is_dir())
    reap.assert_not_called()

    del rows[helper]
    snapshot.reset_mock()

    def reap_after_drain(pid, options):
     self.assertGreaterEqual(snapshot.call_count, 2)
     self.assertEqual(store._binding(), binding)
     return pid, 1 << 8

    reap.side_effect = reap_after_drain
    browser.close()
    reap.assert_called_once_with(PID, os.WNOHANG)
    kill.assert_not_called()
    self.assertIsNone(browser._pid)
    self.assertTrue(lease._released)
    self.assertIsNone(store._binding())
    self.assertFalse(lease.path.exists())

 def facts(self,row):
  return (patch('angelo_agent.fab_browser_ownership.snapshot',return_value={41:row}),
          patch('angelo_agent.fab_browser_ownership.process',side_effect=lambda pid,deadline:{41:row}.get(pid)))
 def test_graceful_only_requests_verified_leader_then_positive_empty_observations(self):
  owner,row=self.owner();snapshot,process_=self.facts(row)
  with snapshot,process_,patch.object(owner,'_observe',side_effect=[[],[]]),patch('os.kill')as kill:
   owner.drain(graceful_only=True)
  kill.assert_called_once_with(41,signal.SIGTERM)
 def test_graceful_unproved_leader_never_signals_or_manufactures_empty_proof(self):
  owner,row=self.owner(proven=False);snapshot,process_=self.facts(row)
  with snapshot,process_,patch('os.kill')as kill,self.assertRaises(OwnershipUnavailable)as caught:
   owner.drain(graceful_only=True)
  kill.assert_not_called();self.assertEqual(caught.exception.code,'PID_UNPROVED')
 def test_changed_leader_identity_refuses_before_any_signal(self):
  owner,row=self.owner();row=dict(row,start='1795692760000000');snapshot,process_=self.facts(row)
  with snapshot,process_,patch('os.kill')as kill,self.assertRaises(OwnershipUnavailable):
   owner.drain(graceful_only=True)
  kill.assert_not_called()

if __name__=='__main__':unittest.main()
