"""Resume must grant a fresh watchdog window, not immediately re-pause."""
from collections import deque
from pathlib import Path
import sys
import threading
from typing import Any
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from local_tools.supervisor import Controller


class ResumeContract(unittest.TestCase):
    def test_explicit_resume_clears_stall_window_without_resetting_game(self):
        c: Any=Controller.__new__(Controller)
        c.control_lock=threading.RLock()
        c.control_epoch=0
        c.positions=deque(['stalled']*30,maxlen=30)
        c.error='Stall: old history'
        c.mode='paused'
        c.count=32
        c.agent=object()
        original_agent=c.agent
        c.last_save='/unchanged/checkpoint.state'
        self.assertTrue(hasattr(c,'resume'),'explicit resume handler is missing')
        c.resume()
        self.assertEqual(list(c.positions),[])
        self.assertEqual(c.mode,'running')
        self.assertIsNone(c.error)
        self.assertEqual(c.count,32)
        self.assertIs(c.agent,original_agent)
        self.assertEqual(c.last_save,'/unchanged/checkpoint.state')


if __name__=='__main__':
    unittest.main()
