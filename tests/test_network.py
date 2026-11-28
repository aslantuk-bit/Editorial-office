import unittest,threading
from studio import network

class NetworkTests(unittest.TestCase):
    def test_total_deadline_interrupts_even_without_inactivity(self):
        self.assertTrue(hasattr(network,'request_deadline'),'Total request deadline missing')
        class Sock:
            closed=False
            def shutdown(self,mode):self.closed=True
            def close(self):self.closed=True
        class Connection:sock=Sock()
        con=Connection()
        with self.assertRaises(TimeoutError):
            with network.request_deadline(con,.01):
                threading.Event().wait(.04)
        self.assertTrue(con.sock.closed)
