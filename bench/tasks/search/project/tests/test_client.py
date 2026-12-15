import os
import unittest

from src import client


class ClientTest(unittest.TestCase):
    def test_token(self):
        os.environ["SERVICE_TOKEN"] = "x"
        self.assertEqual(client.token(), "x")
