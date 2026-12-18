"""Existing imports must resolve to the same functions and classes as their new homes."""

from importlib import import_module
import unittest

import stated


class PackageLayoutTests(unittest.TestCase):
    def test_feature_imports(self):
        from stated.features import definitions, derived, execution, formulas, imported, reading, relationships

        self.assertIs(stated.features.FeatureDefinition, definitions.FeatureDefinition)
        for old, module in (("feature_runs", execution), ("single_reading", reading), ("derived", derived),
                            ("formulas", formulas), ("table_features", imported), ("relationships", relationships)):
            with self.subTest(old=old):
                self.assertIs(import_module("stated." + old), module)
                self.assertIs(getattr(stated, old), module)
