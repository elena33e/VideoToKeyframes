import unittest

from rdflib import URIRef

from ontology.names import local_name


class LocalNameTest(unittest.TestCase):
    def test_after_hash(self):
        self.assertEqual(local_name("https://example.test/o#Coaja_ou"), "Coaja_ou")

    def test_after_slash_without_hash(self):
        self.assertEqual(local_name("https://example.test/o/Coaja_ou"), "Coaja_ou")

    def test_accepts_uriref(self):
        self.assertEqual(local_name(URIRef("https://example.test/o#Ou")), "Ou")

    def test_plain_name_is_unchanged(self):
        self.assertEqual(local_name("Ou"), "Ou")


if __name__ == "__main__":
    unittest.main()