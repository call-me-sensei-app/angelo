# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic private-profile lifetime tests. No browser, network or account sign-in."""
import suite_isolation  # noqa: F401
from contextlib import contextmanager
import json,os
from pathlib import Path
import stat,sys,tempfile,threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,call,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'scripts/addons_core'))
import host_test_policy  # noqa: E402
import fab_posix_facts  # noqa: E402  The POSIX owners: macOS and Linux (fab_posix_facts).
fab_posix_facts.require_posix()
setUpModule, tearDownModule = fab_posix_facts.module_fixture()
from angelo_agent import fab_browser_profile as profile,private_roots
from angelo_agent.fab_browser_process import BrowserProcess,BrowserUnavailable
from angelo_agent.fab_browser_ownership import OwnershipUnavailable
from test_native_private_io import without_blocking
# A short real folder: macOS's /private/tmp (Chrome's profile socket paths are length-limited); elsewhere the
# platform's own temporary folder (there is no /private on Linux or Windows).
SHORT_TMP = '/private/tmp' if sys.platform == 'darwin' else None
PROGRAM='/Applications/Fixture.app/Contents/MacOS/Chrome'

class FabProfileTests(unittest.TestCase):
 @contextmanager
 def store(self):
  with tempfile.TemporaryDirectory(dir=SHORT_TMP) as folder:
   root=Path(folder)
   with patch.object(profile,'snapshot',return_value={}):
    yield profile.ProfileStore(root/'connections',scratch=root/'scratch')
   private_roots.prune()
 def process(self,lease):
  process=BrowserProcess.__new__(BrowserProcess)
  process._lock=threading.RLock();process._pid=None;process._read=process._write=None;process._closed=False
  process._profile_lease=lease;process._program=PROGRAM;process._owner=None
  process._managed_graceful_drained=True   # This fixture supplies an already drained stand-in.
  process._marker='a'*32;process._leader_identity=None;process._record_failure=None
  process._spawn_attempted=True   # Models a browser that was started (its drain is stubbed).
  process.profile=lease.claim(process,PROGRAM);process._profile_identity=lease.identity
  return process
 def test_done_drains_then_retains_and_reopens_same_private_identity(self):
  with self.store() as store:
   lease=store.create();path=lease.path;before=lease.identity
   process=self.process(lease);process.close(retain_profile=True)
   self.assertIsNone(process.profile);self.assertTrue(path.exists());self.assertEqual(store._binding()['state'],'retained')
   reopened=store.resume();self.assertEqual(reopened.identity,before);self.assertEqual(reopened.path,path)
   self.process(reopened).close();self.assertFalse(path.exists());self.assertIsNone(store._binding())
 def test_default_unleased_close_still_erases(self):
  with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
   folder=Path(name)/'profile';folder.mkdir(mode=0o700);process=BrowserProcess.__new__(BrowserProcess)
   process._lock=threading.RLock();process._pid=None;process._read=process._write=None;process._closed=False
   process.profile=folder;info=folder.stat();process._profile_identity=info.st_dev,info.st_ino
   process.close();self.assertFalse(folder.exists());self.assertIsNone(process.profile)
 def test_retention_without_coherent_lease_refuses(self):
  process=BrowserProcess.__new__(BrowserProcess);process._lock=threading.RLock()
  with self.assertRaises(BrowserUnavailable) as caught:process.close(retain_profile=True)
  self.assertEqual(caught.exception.code,'PROFILE_RETENTION_UNAVAILABLE')
 def test_exclusive_profile_lock_prevents_second_reopen(self):
  with self.store() as store:
   lease=store.create();self.process(lease).close(retain_profile=True)
   first=store.resume()
   with self.assertRaises(profile.ProfileUnavailable) as caught:store.resume()
   # The failed reopen never held the lock: no owner, so no cleanup can erase the kept sign-in (break-it part 2,
   # round 2, SHOULD-2). The holder lets go, the host's cleanup runs on what it was handed, the sign-in survives.
   self.assertEqual(caught.exception.code,'PROFILE_REOPEN_INCOMPLETE');self.assertIsNone(caught.exception.owner)
   path=first.path;first._release_lock()
   from angelo_agent import fab_host_state
   self.assertIsNone(fab_host_state.closed_now(caught.exception.owner))
   self.assertTrue(path.exists());self.assertEqual(store._binding()['state'],'retained')
   store.resume().cancel_pending(PROGRAM)
 def test_the_metadata_lock_is_private_under_any_umask_and_an_earlier_one_is_tightened(self):
  """An Ubuntu desktop's per-user umask 002 made connections.lock group-writable, which the store refused."""
  import stat
  from angelo_agent import connections
  previous=os.umask(0o002)
  try:
   with self.store() as store:
    lock=store.directory/'connections.lock'
    with connections.metadata_lock(store.directory):pass
    self.assertEqual(stat.S_IMODE(lock.stat().st_mode),0o600)
    lock.chmod(0o664)   # As an earlier metadata_lock left it.
    lease=store.create();self.process(lease).close()
    self.assertEqual(stat.S_IMODE(lock.stat().st_mode),0o600)   # As creation makes it (review r2, item 3).
  finally:os.umask(previous)
 def test_cancel_and_timeout_purge_keep_other_native_registry_entries(self):
  for action in ('cancel','timeout'):
   with self.subTest(action=action),self.store() as store:
    other=store.directory/'unrelated-native';other.mkdir()
    self.assertTrue(private_roots.remember_profiles(store.directory,[{'native_profile':str(other)}]))
    lease=store.create();path=lease.path;self.process(lease).close()
    self.assertFalse(path.exists());self.assertEqual(private_roots.retained_profiles(store.directory),[str(other)])
 def test_fresh_claim_requires_native_ownership_when_the_guard_exists(self):
  with self.store() as store:
   lease=store.create()
   for query in (None, Mock(return_value=False)):
    with patch.object(profile.owned_paths,'_GUARD',object()), \
         patch.object(profile.owned_paths,'_FAB_DIRECTORY_OWNED',query), \
         patch.object(profile.owned_paths,'_OWN_FAB_DIRECTORY') as register:
     with self.assertRaisesRegex(profile.ProfileUnavailable,'PROFILE_PRIVACY_REGISTRATION_FAILED'):
      lease.claim(object(),PROGRAM)
     with self.assertRaisesRegex(profile.ProfileUnavailable,'PROFILE_PRIVACY_REGISTRATION_FAILED'):
      lease.cancel_pending(PROGRAM)
     if query is not None:
      self.assertEqual(query.call_args_list, [call(str(lease.path), *lease.identity)] * 2)
     register.assert_not_called()
     self.assertIsNone(lease._browser)
     self.assertEqual(store._binding(),lease._row)
     self.assertTrue(lease.path.is_dir())
   self.process(lease).close()
 def test_cold_resume_preserves_persisted_profile_on_early_cancel_or_claim_failure(self):
  from angelo_agent import fab_browser_connection as connection
  for failure in ('cancel','claim'):
   with self.subTest(failure=failure),self.store() as store:
    lease=store.create();self.process(lease).close(retain_profile=True)
    retained=store._binding()
    restarted=profile.ProfileStore(store.directory,scratch=store.scratch)
    stop=threading.Event()
    def resume():
     reopened=original_resume()
     if failure=='cancel':stop.set()
     return reopened
    original_resume=restarted.resume
    with patch.object(restarted,'resume',side_effect=resume), \
         patch.object(connection,'chrome_program',return_value=PROGRAM), \
         patch.object(profile.owned_paths,'fab_directory_owned',return_value=False) as locally_owned, \
         patch.object(profile,'snapshot',side_effect=OwnershipUnavailable('Browser helper inspection unknown')), \
         patch.object(Path,'is_file',return_value=True),patch('os.posix_spawn') as spawn:
     with self.assertRaises(BrowserUnavailable) as caught:
      connection.create_owned_connection(store=restarted,startup_stop=stop,login_mode='manual')
     self.assertEqual(caught.exception.code,'CANCELLED' if failure=='cancel' else 'PROFILE_UNAVAILABLE')
     spawn.assert_not_called();locally_owned.assert_not_called()
    self.assertEqual(restarted._binding(),retained)
    reopened=restarted.resume()
    self.assertEqual(reopened.identity,lease.identity)
    with patch.object(profile.owned_paths,'fab_directory_owned',return_value=False) as locally_owned, \
         patch('angelo_agent.fab_browser_process.chrome_program',return_value=PROGRAM):
     reopened.purge_retained()
    locally_owned.assert_not_called()
    self.assertFalse(lease.path.exists())
 def test_disconnect_retries_registry_after_profile_removal(self):
  with self.store() as store:
   lease=store.create();browser=self.process(lease)
   primary=store.directory/private_roots.RETAINED_PROFILES
   backup=store.directory/private_roots.LAST_GOOD
   primary.write_text(json.dumps([str(lease.path),'/other-primary']))
   backup.write_text(json.dumps([str(lease.path),'/other-backup']))
   writer=store._write_metadata
   def write(name,payload):
    if name==private_roots.LAST_GOOD:
     raise OSError('Fixture replace refused')
    writer(name,payload)
   with patch.object(store,'_write_metadata',side_effect=write):
    with self.assertRaises(BrowserUnavailable) as caught:browser.close()
   self.assertEqual(caught.exception.reason,'PROFILE_PRIVACY_REGISTRATION_FAILED')
   self.assertIs(caught.exception.owner,browser);self.assertIs(lease._browser,browser)
   self.assertEqual(store._binding()['state'],'cleanup_required')
   self.assertFalse(lease.path.exists())
   self.assertEqual(json.loads(primary.read_text()),['/other-primary'])
   require_writable=profile.owned_paths.require_writable
   def writable(path):
    self.assertNotEqual(path,lease.path)
    return require_writable(path)
   with patch.object(lease,'validate',side_effect=AssertionError('Removed profile was reopened')), \
        patch.object(lease,'_remove_profile',side_effect=AssertionError('Completed deletion was replayed')), \
        patch.object(private_roots,'retire_fab_profile',side_effect=AssertionError('Retirement was replayed')), \
        patch.object(profile.owned_paths,'require_writable',side_effect=writable):
    browser.close()
   self.assertTrue(lease._released);self.assertIsNone(store._binding())
   self.assertEqual(json.loads(backup.read_text()),['/other-backup'])
 def test_failed_tree_removal_keeps_the_exact_hold_until_retry(self):
  with self.store() as store:
   lease=store.create()
   held=private_roots._held[lease.identity]
   descriptor=held.descriptor
   retire=Mock(return_value=True)
   with patch.object(profile.owned_paths,'_GUARD',object()), \
        patch.object(profile.owned_paths,'_FAB_DIRECTORY_OWNED',return_value=True), \
        patch.object(profile.owned_paths,'_RETIRE_DIRECTORY',retire):
    with patch.object(profile,'_clear_profile_directory',side_effect=OSError('fixture delete refused')), \
         self.assertRaisesRegex(profile.ProfileUnavailable,'PROFILE_REMOVE_UNPROVED') as caught:
     lease.cancel_pending(PROGRAM)
    self.assertIs(caught.exception.owner,lease)
    retire.assert_not_called()
    self.assertFalse(lease._profile_removed)
    self.assertTrue(lease.path.is_dir())
    self.assertEqual(store._binding(),dict(lease._row,state='cleanup_required'))
    self.assertIs(private_roots._held[lease.identity],held)
    info=os.fstat(descriptor)
    self.assertEqual((info.st_dev,info.st_ino),lease.identity)
    lease.cancel_pending(PROGRAM)
    retire.assert_called_once_with(str(lease.path),*lease.identity)
   self.assertFalse(private_roots.alive(lease.identity))
   self.assertIsNone(private_roots.owner_token(lease.identity))
   self.assertIsNone(store._binding())
   with self.assertRaises(OSError):os.fstat(descriptor)
 def test_native_retirement_refusal_reserves_the_same_binding_and_privacy_hold(self):
  with self.store() as store:
   lease=store.create()
   records=[str(lease.path)]
   held=private_roots._held[lease.identity]
   retire=Mock(return_value=False)
   with patch.object(profile.owned_paths,'_GUARD',object()), \
        patch.object(profile.owned_paths,'_FAB_DIRECTORY_OWNED',return_value=True), \
        patch.object(profile.owned_paths,'_RETIRE_DIRECTORY',retire):
    with self.assertRaisesRegex(profile.ProfileUnavailable,'PROFILE_PRIVACY_REGISTRATION_FAILED') as caught:
     lease.cancel_pending(PROGRAM)
    self.assertIs(caught.exception.owner,lease)
    self.assertTrue(lease._profile_removed)
    self.assertFalse(lease.path.exists())
    private_roots.prune()
    self.assertIs(private_roots._held[lease.identity],held)
    self.assertTrue(private_roots.alive(lease.identity))
    self.assertEqual(store._binding(),dict(lease._row,state='cleanup_required'))
    for name in (private_roots.RETAINED_PROFILES,private_roots.LAST_GOOD):
     self.assertEqual(json.loads((store.directory/name).read_text()),records)
    retire.assert_called_once_with(str(lease.path),*lease.identity)
    retire.return_value=True
    with patch.object(lease,'_remove_profile',side_effect=AssertionError('Completed deletion was replayed')):
     lease.cancel_pending(PROGRAM)
   self.assertEqual(retire.call_count,2)
   self.assertFalse(private_roots.alive(lease.identity))
   self.assertIsNone(store._binding())
 def test_checked_profile_root_is_required_before_traversal(self):
  for observation in ('different_directory','different_type','unknown_inode'):
   with self.subTest(observation=observation),self.store() as store:
    lease=store.create()
    unrelated=store.scratch/'unrelated';unrelated.mkdir()
    owned_file=lease.path/'owned';owned_file.write_text('profile')
    other_file=unrelated/'sentinel';other_file.write_text('unrelated')
    real_check=profile.private_io._require_directory_identity
    observed={'different_directory':unrelated.stat(),'different_type':owned_file.stat(),
              'unknown_inode':SimpleNamespace(st_mode=stat.S_IFDIR,st_dev=lease.identity[0],st_ino=0)}[observation]
    def require(_info,identity,name):
     real_check(observed,identity,name)
    with patch.object(profile.private_io,'_require_directory_identity',side_effect=require), \
         patch.object(profile,'_clear_profile_directory') as clear, \
         patch.object(private_roots,'retire_fab_profile') as retire, \
         self.assertRaisesRegex(profile.ProfileUnavailable,'PROFILE_ROOT_CHANGED') as caught:
     lease.cancel_pending(PROGRAM)
    clear.assert_not_called();retire.assert_not_called()
    self.assertIs(caught.exception.owner,lease)
    self.assertTrue(private_roots.alive(lease.identity))
    self.assertEqual(store._binding(),dict(lease._row,state='cleanup_required'))
    self.assertEqual(owned_file.read_text(),'profile');self.assertEqual(other_file.read_text(),'unrelated')
    lease.cancel_pending(PROGRAM)
 def test_nested_profile_purge_unlinks_symlinks_without_following_them(self):
  with self.store() as store:
   lease=store.create()
   nested=lease.path/'cache'/'partition\\local';nested.mkdir(parents=True)
   (nested/'data').write_text('profile')
   unrelated=store.scratch/'unrelated';unrelated.mkdir()
   sentinel=unrelated/'keep';sentinel.write_text('unrelated')
   (nested/'link').symlink_to(unrelated,target_is_directory=True)
   lease.cancel_pending(PROGRAM)
   self.assertFalse(lease.path.exists());self.assertIsNone(store._binding())
   self.assertEqual(sentinel.read_text(),'unrelated')
 def test_purge_preserves_checked_lease_entries_across_case_variants(self):
  with self.store() as store:
   lease=store.create()
   preserved, content = {}, []
   for name in (private_roots.OWNER, profile.PROFILE_LOCK):
    canonical, variant = lease.path/name, lease.path/name.swapcase()
    original = canonical.stat()
    if variant.exists():
     temporary = lease.path/'rename-hop'
     canonical.rename(temporary)
     temporary.rename(variant)
     self.assertIn(variant.name, os.listdir(lease.path))
     preserved[variant] = original
    else:
     variant.write_text('distinct profile content')
     preserved[canonical] = original
     content.append(variant)
   unrelated = lease.path/(private_roots.OWNER+'.cache')
   unrelated.write_text('similar name')
   content.append(unrelated)
   real_unlink = os.unlink
   def refuse_first_lease_unlink(name, *, dir_fd):
    if name == private_roots.OWNER:
     raise OSError('fixture postpones lease entry unlink')
    return real_unlink(name, dir_fd=dir_fd)
   with patch('os.unlink', side_effect=refuse_first_lease_unlink), \
        self.assertRaisesRegex(profile.ProfileUnavailable,'PROFILE_REMOVE_UNPROVED') as caught:
    lease.cancel_pending(PROGRAM)
   self.assertIs(caught.exception.owner,lease)
   self.assertFalse(lease._removed_lease_entries)
   for path, original in preserved.items():
    current = path.stat()
    self.assertEqual((current.st_dev,current.st_ino),(original.st_dev,original.st_ino))
   for path in content:
    self.assertFalse(path.exists())
   lease.cancel_pending(PROGRAM)
   self.assertTrue(lease._released)
   self.assertFalse(lease.path.exists())
   self.assertIsNone(store._binding())
 def test_partial_profile_removal_leaves_a_same_owner_retry(self):
  for refusal in ('lock_unlink_failed','changed_name','rmdir_failed'):
   with self.subTest(refusal=refusal),self.store() as store:
    lease=store.create()
    real_stat=os.stat;real_rmdir=os.rmdir;real_unlink=os.unlink
    removals=[]
    def named(path,*args,**kwargs):
     if (refusal=='changed_name' and path==lease.path.name and kwargs.get('dir_fd') is not None
             and profile.PROFILE_LOCK in lease._removed_lease_entries):
      return SimpleNamespace(st_mode=stat.S_IFDIR,st_dev=lease.identity[0],st_ino=0)
     return real_stat(path,*args,**kwargs)
    def unlink(name,*,dir_fd):
     if refusal=='lock_unlink_failed' and name==profile.PROFILE_LOCK:
      raise OSError('fixture lock unlink refused')
     return real_unlink(name,dir_fd=dir_fd)
    def remove(name,*,dir_fd):
     if name==lease.path.name:
      removals.append(name)
      raise OSError('fixture rmdir refused')
     return real_rmdir(name,dir_fd=dir_fd)
    with patch('os.stat',side_effect=named),patch('os.rmdir',side_effect=remove),patch('os.unlink',side_effect=unlink), \
         patch.object(private_roots,'retire_fab_profile') as retire, \
         self.assertRaises(profile.ProfileUnavailable) as caught:
     lease.cancel_pending(PROGRAM)
    retire.assert_not_called()
    self.assertIs(caught.exception.owner,lease)
    self.assertEqual(removals,[lease.path.name] if refusal=='rmdir_failed' else [])
    self.assertTrue(lease.path.is_dir());self.assertTrue(private_roots.alive(lease.identity))
    self.assertEqual(store._binding(),dict(lease._row,state='cleanup_required'))
    self.assertFalse((lease.path/private_roots.OWNER).exists())
    self.assertEqual((lease.path/profile.PROFILE_LOCK).exists(),refusal=='lock_unlink_failed')
    lease.cancel_pending(PROGRAM)
    self.assertTrue(lease._released);self.assertIsNone(store._binding())
 def test_unreadable_python_descriptor_never_attempts_native_retirement(self):
  with self.store() as store:
   lease=store.create()
   descriptor=private_roots._held[lease.identity].descriptor
   fstat=os.fstat
   def unavailable(fd):
    if fd==descriptor:raise OSError('fixture fstat unproved')
    return fstat(fd)
   retire=Mock(return_value=True)
   with patch.object(profile.owned_paths,'_GUARD',object()), \
        patch.object(profile.owned_paths,'_FAB_DIRECTORY_OWNED',return_value=True), \
        patch.object(profile.owned_paths,'_RETIRE_DIRECTORY',retire):
    with patch('os.fstat',side_effect=unavailable), self.assertRaises(profile.ProfileUnavailable):
     lease.cancel_pending(PROGRAM)
    retire.assert_not_called()
    self.assertTrue(private_roots.alive(lease.identity))
    self.assertEqual(store._binding(),dict(lease._row,state='cleanup_required'))
    lease.cancel_pending(PROGRAM)
 def test_changed_owner_token_refuses_without_erasing_profile(self):
  with self.store() as store:
   lease=store.create();self.process(lease).close(retain_profile=True)
   marker=lease.path/private_roots.OWNER;original=marker.read_text();marker.write_text('b'*32)
   with self.assertRaises(profile.ProfileUnavailable):store.resume()
   self.assertTrue(lease.path.exists());marker.write_text(original)
   store.resume().cancel_pending(PROGRAM)
 def test_changed_directory_identity_refuses_without_erasing_either_folder(self):
  with self.store() as store:
   lease=store.create();self.process(lease).close(retain_profile=True)
   original=lease.path;renamed=original.with_name(original.name+'-saved');original.rename(renamed);original.mkdir(mode=0o700)
   with self.assertRaises(profile.ProfileUnavailable):store.resume()
   self.assertTrue(renamed.exists());self.assertTrue(original.exists())
   original.rmdir();renamed.rename(original);store.resume().cancel_pending(PROGRAM)
 def test_profile_symlink_replacement_never_reads_or_erases_outside_folder(self):
  with self.store() as store:
   lease=store.create();self.process(lease).close(retain_profile=True)
   original=lease.path;saved=original.with_name(original.name+'-saved');original.rename(saved)
   outside=store.directory/'outside';outside.mkdir();sentinel=outside/'preserve';sentinel.write_text('unrelated')
   original.symlink_to(outside,target_is_directory=True)
   with self.assertRaises(profile.ProfileUnavailable):store.resume()
   self.assertEqual(sentinel.read_text(),'unrelated');original.unlink();saved.rename(original)
   store.resume().cancel_pending(PROGRAM)
 def test_saved_current_uid_mismatch_refuses_without_erasing(self):
  with self.store() as store:
   lease=store.create();self.process(lease).close(retain_profile=True)
   binding=store.directory/profile.BINDING;original=binding.read_text();row=json.loads(original);row['uid']=os.getuid()+1;binding.write_text(json.dumps(row))
   with self.assertRaises(profile.ProfileUnavailable):store.resume()
   self.assertTrue(lease.path.exists());binding.write_text(original);store.resume().cancel_pending(PROGRAM)
 def test_lifetime_lock_replacement_refuses_until_exact_held_file_restored(self):
  with self.store() as store:
   lease=store.create();lock=lease.path/profile.PROFILE_LOCK;saved=lock.with_name(lock.name+'-saved');lock.rename(saved)
   lock.write_text('');lock.chmod(0o600)
   with self.assertRaises(profile.ProfileUnavailable) as caught:lease.validate()
   self.assertEqual(caught.exception.code,'PROFILE_LOCK_CHANGED');self.assertIsNotNone(lease._fd)
   lock.unlink();saved.rename(lock);lease.cancel_pending(PROGRAM)
 def test_singleton_or_live_profile_user_refuses_before_signal(self):
  with self.store() as store:
   lease=store.create();singleton=lease.path/'SingletonLock';singleton.write_text('fixture')
   with patch('os.kill') as kill:
    with self.assertRaises(profile.ProfileUnavailable):lease.claim(object(),PROGRAM)
   kill.assert_not_called();singleton.unlink()
   row=dict(pid=41,parent=1,group=41,start='1795692750000000',program=PROGRAM,zombie=False)
   named={41:PROGRAM+' --user-data-dir='+str(lease.path)}   # Its arguments name the profile: in use.
   with patch.object(profile,'snapshot',return_value={41:row}),patch.object(profile,'process',return_value=row),\
     patch.object(profile,'arguments_text',return_value=named),patch('os.kill') as kill:
    with self.assertRaises(profile.ProfileUnavailable) as caught:lease.claim(object(),PROGRAM)
    self.assertEqual(caught.exception.code,'PROFILE_IN_USE')
   kill.assert_not_called();lease.cancel_pending(PROGRAM)
 def test_partial_browser_constructor_error_retains_exact_owner(self):
  with self.store() as store:
   lease=store.create();process=BrowserProcess.__new__(BrowserProcess)
   original=lease.claim
   def fail_after_claim(browser,program):
    original(browser,program)
    raise PermissionError('private detail')
   with patch('pathlib.Path.is_file',return_value=True),patch.object(lease,'claim',side_effect=fail_after_claim),patch('os.posix_spawn') as spawn:
    with self.assertRaises(BrowserUnavailable) as caught:BrowserProcess.__init__(process,program=PROGRAM,profile_lease=lease)
   self.assertEqual(caught.exception.code,'PROFILE_START_FAILED');self.assertIs(caught.exception.owner,process);spawn.assert_not_called()
   self.assertTrue(lease.path.exists());process.close();self.assertFalse(lease.path.exists())
 def test_unknown_native_drain_keeps_lease_and_profile(self):
  with self.store() as store:
   lease=store.create();process=self.process(lease);process._pid=41
   def refuse():raise OwnershipUnavailable('Browser helper ownership unknown')
   process._owner=SimpleNamespace(wait_for_exit=lambda deadline:refuse())
   with patch.object(process,'call'),patch('os.waitpid') as wait,patch('os.kill') as kill:
    with self.assertRaises(BrowserUnavailable) as caught:process.close(retain_profile=True)
   self.assertIs(caught.exception.owner,process);self.assertTrue(lease.path.exists());self.assertIsNotNone(lease._fd)
   wait.assert_not_called();kill.assert_not_called()
   process._pid=None;process.close()
 def test_unknown_reap_return_prevents_a_second_drain_or_signal(self):
  with self.store() as store:
   lease=store.create();process=self.process(lease);process._pid=41
   process._owner=SimpleNamespace(drain=Mock())
   with patch('os.waitpid',side_effect=OSError('unknown reap return')) as wait,patch('os.kill') as kill:
    with self.assertRaises(BrowserUnavailable):process.close()
    with self.assertRaises(BrowserUnavailable) as caught:process.close()
   self.assertEqual(caught.exception.reason,'LEADER_UNREAPED')
   process._owner.drain.assert_called_once_with()
   wait.assert_called_once()
   kill.assert_not_called()
   self.assertTrue(lease.path.exists())
   process._pid=None;process.close()
 def test_uncertain_pipe_close_retains_owner_and_never_retries_descriptor_number(self):
  with self.store() as store:
   lease=store.create();process=self.process(lease);read,write=os.pipe();process._read=read
   try:
    with patch('os.close',side_effect=OSError('uncertain')) as close:
     with self.assertRaises(BrowserUnavailable) as caught:process.close()
     self.assertIs(caught.exception.owner,process)
    with patch('os.close') as close:
     with self.assertRaises(BrowserUnavailable):process.close()
     close.assert_not_called()
    self.assertTrue(lease.path.exists())
   finally:
    os.close(read);os.close(write);process._read=None;process._pipe_close_failed=False;process.close()
 def test_connection_handoff_activates_exact_target_without_dom_or_credentials(self):
  from angelo_agent.fab_browser_connection import Connection
  connection=Connection.__new__(Connection);connection._lock=threading.RLock();connection._target='owned-target'
  browser=SimpleNamespace(call=__import__('unittest.mock',fromlist=['Mock']).Mock(return_value={}))
  connection._browser=browser
  self.assertEqual(connection.begin_login(),dict(state='user_sign_in_pending',account_verified=False,downloads_enabled=False))
  browser.call.assert_called_once_with('Target.activateTarget',{'targetId':'owned-target'},stop=None)
 def test_active_human_login_blocks_dom_and_search_and_done_is_not_account_proof(self):
  from angelo_agent.fab_browser_connection import Connection
  from unittest.mock import Mock
  connection=Connection.__new__(Connection);connection._lock=threading.RLock();connection._target='owned-target';connection._browser=SimpleNamespace(call=Mock(return_value={}))
  connection.begin_login();connection._browser.call.reset_mock()
  for operation in (connection.state,connection.page_facts,lambda:connection.start_search('rug')):
   with self.assertRaises(BrowserUnavailable) as caught:operation()
   self.assertEqual(caught.exception.code,'USER_SIGN_IN_PENDING')
  connection._browser.call.assert_not_called()
  result=connection.acknowledge_user_login(completed=True)
  self.assertFalse(result['account_verified']);self.assertFalse(result['downloads_enabled'])
  self.assertEqual(result['state'],'user_reported_complete')
 def test_connection_retention_forwards_only_explicit_policy(self):
  from angelo_agent.fab_browser_connection import Connection
  with self.store() as store:
   lease=store.create();process=self.process(lease)
   connection=Connection.__new__(Connection);connection._lock=threading.RLock();connection._browser=process;connection._session='session';connection._target='target'
   connection.close(retain_profile=True);self.assertIsNone(connection._browser);self.assertTrue(lease.path.exists())
   store.resume().cancel_pending(PROGRAM)
 def test_lock_close_that_succeeds_then_raises_never_touches_reused_same_inode_fd(self):
  with self.store() as store:
   lease=store.create();process=self.process(lease);original_close=os.close;original_fd=lease._fd;replacement=[]
   def uncertain(fd):
    if fd!=original_fd:return original_close(fd)
    original_close(fd)
    reopened=os.open(lease.path/profile.PROFILE_LOCK,os.O_RDONLY)
    if reopened!=fd:os.dup2(reopened,fd);original_close(reopened)
    replacement.append(fd)
    raise OSError('close completed then failed')
   try:
    with patch('os.close',side_effect=uncertain):
     with self.assertRaises(BrowserUnavailable) as caught:process.close(retain_profile=True)
    self.assertIs(caught.exception.owner,process);self.assertTrue(lease._fd_uncertain)
    with patch('os.close') as close,patch('os.fstat') as fstat:
     with self.assertRaises(BrowserUnavailable):process.close(retain_profile=True)
     close.assert_not_called();fstat.assert_not_called()
    self.assertEqual(os.fstat(replacement[0]).st_ino,lease._lock_identity[1])
   finally:
    for fd in replacement:original_close(fd)
    lease._fd=None;lease._released=True
 def test_factory_already_cancelled_never_allocates_or_probes_browser(self):
  from angelo_agent import fab_browser_connection as connection
  from unittest.mock import Mock
  stop=threading.Event();stop.set();store=Mock()
  with patch.object(connection,'chrome_program') as chrome:
   with self.assertRaises(BrowserUnavailable) as caught:connection.create_owned_connection(stop=stop,store=store)
  self.assertEqual(caught.exception.code,'CANCELLED');chrome.assert_not_called();self.assertEqual(store.mock_calls,[])
 def test_connection_lifetime_stop_combines_with_each_operation_stop(self):
  from angelo_agent.fab_browser_connection import Connection
  class Fake:
   def __init__(self,root):self.calls=[]
   def call(self,method,params=None,**kwargs):
    self.calls.append((method,params,kwargs))
    if method=='Target.createTarget':return {'targetId':'target'}
    if method=='Target.attachToTarget':return {'sessionId':'session'}
    if method=='Runtime.evaluate':return {'result':{'value':{'state':'site_visible'}}}
    return {}
   def close(self):pass
  lifetime=threading.Event();operation=threading.Event();connection=Connection(browser_factory=Fake,stop=lifetime)
  self.assertTrue(all(call[2]['stop'] is lifetime for call in connection._browser.calls))
  connection.state(stop=operation);combined=connection._browser.calls[-1][2]['stop'];self.assertFalse(combined.is_set())
  lifetime.set();self.assertTrue(combined.is_set());lifetime.clear();operation.set();self.assertTrue(combined.is_set())
  connection.close()
 def test_metadata_close_uncertainty_retains_partial_profile_owner_without_retry(self):
  with self.store() as store:
   original_close=os.close;failed=[False]
   def uncertain(fd):
    info=os.fstat(fd);lock=store.directory/'connections.lock'
    if lock.exists() and (info.st_dev,info.st_ino)==(lock.stat().st_dev,lock.stat().st_ino) and not failed[0]:
     failed[0]=True;original_close(fd);raise OSError('metadata close completed then failed')
    return original_close(fd)
   with patch('os.close',side_effect=uncertain):
    with self.assertRaises(profile.ProfileUnavailable) as caught:store.create()
   lease=caught.exception.owner;self.assertIs(type(lease),profile.ProfileLease);self.assertTrue(lease.path.exists())
   try:
    with patch('os.open') as opened:
     with self.assertRaises(profile.ProfileUnavailable):
      with store._transaction():pass
     opened.assert_not_called()
   finally:
    if lease._fd is not None:original_close(lease._fd);lease._fd=None;lease._released=True
 def test_public_search_bridge_returns_only_existing_unverified_metadata(self):
  from angelo_agent.fab_browser_connection import Connection
  from unittest.mock import Mock
  connection=Connection.__new__(Connection);connection._lock=threading.RLock();connection._stop=None
  expected=dict(items=[{'id':'fab:05d847c0-7ab9-435c-8ca6-d18216b01c17','access':'unverified','import_ready':False}],metadata_only=True,account_verified=False,import_ready=False,scene_changed=False)
  connection.start_search=Mock();connection.public_results=Mock(return_value=expected)
  self.assertIs(connection.public_search('rug',8,None),expected)
  self.assertEqual(connection.start_search.call_args.args,('rug',));self.assertEqual(connection.public_results.call_args.kwargs['limit'],8)
 def test_closed_owner_refuses_account_listing_download_before_producer_entry(self):
  from angelo_agent.fab_browser_connection import Connection
  from angelo_agent import fab_browser_identity, fab_browser_listing_owner, fab_browser_selected
  connection=Connection.__new__(Connection)
  # These producers now exist. An unacquired/closed owner must refuse before entering any of them.
  with patch.object(fab_browser_identity,'read_current_account') as account, \
       patch.object(fab_browser_listing_owner,'listing') as listing, \
       patch.object(fab_browser_selected,'open_selected') as download:
   for operation in (lambda:connection.current_account(None),lambda:connection.listing('uuid',None),lambda:connection.open_selected(None,None,None,None,256*1024*1024)):
    with self.assertRaises(BrowserUnavailable) as caught:operation()
    self.assertEqual(caught.exception.code,'CLOSED')
   account.assert_not_called();listing.assert_not_called();download.assert_not_called()
 def test_privacy_registration_failure_retains_partial_owner_for_cancel(self):
  with self.store() as store:
   with patch.object(private_roots,'remember_profiles',return_value=False):
    with self.assertRaises(profile.ProfileUnavailable) as caught:store.create()
   lease=caught.exception.owner;self.assertIs(type(lease),profile.ProfileLease);self.assertTrue(lease.path.exists())
   lease.cancel_pending(PROGRAM);self.assertFalse(lease.path.exists())

 def test_unknown_process_inspection_refuses_claim_and_leaves_profile_owned(self):
  with self.store() as store:
   lease=store.create()
   with patch.object(profile,'snapshot',side_effect=OwnershipUnavailable('Browser helper inspection unknown')):
    with self.assertRaises(profile.ProfileUnavailable) as caught:lease.claim(object(),PROGRAM)
   self.assertEqual(caught.exception.code,'PROFILE_INSPECTION_UNPROVED')
   self.assertIsNone(lease._browser)
   lease.cancel_pending(PROGRAM)

 def test_registry_refusal_is_bounded_in_create_and_before_purge(self):
  for operation in ('create','purge'):
   for name in (private_roots.RETAINED_PROFILES,private_roots.LAST_GOOD):
    with self.subTest(operation=operation,name=name),self.store() as store:
     registry=store.directory/name
     if operation=='create':
      call=store.create
     else:
      lease=store.create()
      browser=self.process(lease)
      call=browser.close
     original=registry.read_bytes() if registry.exists() else None
     registry.unlink(missing_ok=True)
     os.mkfifo(registry,0o600)
     refused=without_blocking(self,call)['error']
     self.assertTrue(registry.exists())
     registry.unlink()
     if original is not None:
      registry.write_bytes(original);registry.chmod(0o600)
     if operation=='create':
      self.assertEqual(refused.code,'PROFILE_CREATION_INCOMPLETE')
      self.assertIsNone(store._binding())
      refused.owner.cancel_pending(PROGRAM)
     else:
      self.assertEqual(refused.reason,'PROFILE_PRIVACY_REGISTRATION_FAILED')
      self.assertTrue(lease.path.exists())
      self.assertEqual(store._binding(),lease._row)
      browser.close()

 def test_create_recovers_from_valid_last_good_if_primary_is_missing(self):
  with self.store() as store:
   other=store.directory/'other-profile';other.mkdir()
   self.assertTrue(private_roots.remember_profiles(store.directory,[{'native_profile':str(other)}]))
   (store.directory/private_roots.RETAINED_PROFILES).unlink()
   lease=store.create()
   self.assertEqual(set(private_roots.retained_profiles(store.directory)),{str(other),str(lease.path)})
   lease.cancel_pending(PROGRAM)
if __name__=='__main__':unittest.main()
