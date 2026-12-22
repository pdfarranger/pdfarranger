import os
import tempfile
import unittest
from unittest import mock

from gi.repository import Gtk

from pdfarranger.config import Config
from pdfarranger.image_exporter import ImageExporter


class ConfigImageExportTest(unittest.TestCase):
    """Test the image export options of Config."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)
        self.config_file = os.path.join(self.tmp_dir.name, 'config.ini')
        patcher = mock.patch.object(Config, '_config_file', return_value=self.config_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = Config('pdfarranger-test')

    def test_default_ppi(self):
        """The default image PPI is 150."""
        self.assertEqual(self.config.image_ppi(), 150)

    def test_set_image_ppi(self):
        """image_ppi can be changed and is saved to the configuration file."""
        self.config.set_image_ppi(300)
        self.assertEqual(self.config.image_ppi(), 300)
        self.config.save()
        self.assertEqual(Config('pdfarranger-test').image_ppi(), 300)

    def test_image_export_dialog_ok(self):
        """OK returns the selected options and stores them in the configuration."""
        dialog = mock.Mock()
        dialog.run.return_value = Gtk.ResponseType.OK
        ppi = mock.Mock()
        ppi.get_value_as_int.return_value = 300
        optimize = mock.Mock()
        optimize.get_active.return_value = True
        greyscale = mock.Mock()
        greyscale.get_active.return_value = True
        widgets = (mock.Mock(), ppi, optimize, greyscale)
        with mock.patch('pdfarranger.config.Gtk.Dialog', return_value=dialog), \
                mock.patch.object(self.config, '_image_export_widgets', return_value=widgets):
            options = self.config.image_export_dialog(None)

        self.assertEqual(options, {'ppi': 300, 'optimize': True, 'greyscale': True})
        self.assertEqual(self.config.image_ppi(), 300)
        self.assertTrue(self.config.optimize())
        self.assertTrue(self.config.greyscale())
        dialog.destroy.assert_called_once_with()

    def test_image_export_dialog_cancel(self):
        """Cancel returns None and does not change the configuration."""
        dialog = mock.Mock()
        dialog.run.return_value = Gtk.ResponseType.CANCEL
        widgets = (mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock())
        with mock.patch('pdfarranger.config.Gtk.Dialog', return_value=dialog), \
                mock.patch.object(self.config, '_image_export_widgets', return_value=widgets):
            options = self.config.image_export_dialog(None)

        self.assertIsNone(options)
        self.assertEqual(self.config.image_ppi(), 150)
        self.assertFalse(self.config.optimize())
        self.assertFalse(self.config.greyscale())
        dialog.destroy.assert_called_once_with()


class ImageExporterOptionsTest(unittest.TestCase):
    """Test that ImageExporter can use per-export options."""

    @staticmethod
    def _config(ppi=150, optimize=False, greyscale=False):
        config = mock.Mock()
        config.image_ppi.return_value = ppi
        config.optimize.return_value = optimize
        config.greyscale.return_value = greyscale
        return config

    @staticmethod
    def _export(config, options=None):
        page = mock.Mock()
        exporter = ImageExporter([], [page], {}, ['out.png'], config, None,
                                 'SELECTED_TO_PNG', None,
                                 image_export_options=options)
        return page, exporter

    def test_defaults_from_config(self):
        """Without options the exporter uses the configuration values."""
        page, exporter = self._export(self._config(150, True, True))

        self.assertEqual(exporter.ppi, 150)
        self.assertTrue(exporter.optimize)
        self.assertTrue(exporter.greyscale)
        self.assertAlmostEqual(page.zoom, 150 / 72)

    def test_override_all_options(self):
        """Per-export options override all configuration values."""
        config = self._config(150, False, False)
        page, exporter = self._export(config, {'ppi': 300, 'optimize': True, 'greyscale': True})

        self.assertEqual(exporter.ppi, 300)
        self.assertTrue(exporter.optimize)
        self.assertTrue(exporter.greyscale)
        self.assertAlmostEqual(page.zoom, 300 / 72)

    def test_partial_override(self):
        """Options which are not overridden fall back to the configuration."""
        page, exporter = self._export(self._config(150, True, False), {'ppi': 600})

        self.assertEqual(exporter.ppi, 600)
        self.assertTrue(exporter.optimize)
        self.assertFalse(exporter.greyscale)
        self.assertAlmostEqual(page.zoom, 600 / 72)


if __name__ == '__main__':
    unittest.main()
