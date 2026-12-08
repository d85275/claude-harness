import unittest

import textutil


class SlugifyTest(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(textutil.slugify("Hello, World!"), "hello-world")


if __name__ == "__main__":
    unittest.main()
