"""Existing imports must resolve to the same functions and classes as their new homes."""

from importlib import import_module
import unittest

import stated


class PackageLayoutTests(unittest.TestCase):
    def assert_legacy_imports(self, *modules):
        for module in modules:
            name = module.__name__.split(".")[-1]
            with self.subTest(name=name):
                self.assertIs(import_module("stated." + name), module)
                self.assertIs(getattr(stated, name), module)

    def test_entry_points_and_legacy_imports(self):
        from stated import api, base_release, cli, examples
        from stated.agents import answers, harness
        from stated.api import documents, fetch, tables
        from stated.base_release import acquisition_filings
        from stated.catalog import serve
        from stated.cli import doctor
        from stated.examples import demo
        from stated.features import disclosures
        from stated.storage import workspace
        from stated.utils import _version, dates, frames

        self.assert_legacy_imports(answers, harness, documents, fetch, tables, acquisition_filings, serve,
                                   doctor, demo, disclosures, workspace, _version, dates, frames)
        self.assertIs(stated.Feature, api.Feature)
        self.assertIs(stated.Documents, api.Documents)
        self.assertIs(stated.TableFeature, api.TableFeature)
        self.assertIs(stated.join_tables, api.join_tables)
        self.assertIs(cli.main, cli.commands.main)
        self.assertIs(base_release.build, base_release.builder.build)
        self.assertIs(examples.transcripts, examples.offline.transcripts)

    def test_feature_imports(self):
        from stated.features import definitions, derived, execution, formulas, imported, reading, relationships

        self.assertIs(stated.features.FeatureDefinition, definitions.FeatureDefinition)
        for old, module in (("feature_runs", execution), ("single_reading", reading), ("derived", derived),
                            ("formulas", formulas), ("table_features", imported), ("relationships", relationships)):
            with self.subTest(old=old):
                self.assertIs(import_module("stated." + old), module)
                self.assertIs(getattr(stated, old), module)

    def test_data_and_analytics_imports(self):
        from stated.analytics import factor_fit, factors, returns
        from stated.catalog import layer_writer, pull, releases
        from stated.retrieval import embedding, vector_index
        from stated.storage import records, store

        self.assert_legacy_imports(factor_fit, factors, returns, layer_writer, pull, releases,
                                   embedding, vector_index, store)
        self.assertIs(stated.RecordStore, store.RecordStore)
        for cls in (records.Record, records.Link, records.Citation, records.SourceSegment, records.DocumentContext):
            self.assertIs(getattr(stated, cls.__name__), cls)
            self.assertIs(getattr(store, cls.__name__), cls)
        self.assertIs(stated.factor_returns, returns.factor_returns)
