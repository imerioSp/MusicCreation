"""Test per il comando Telegram /drivesocial."""

import unittest
from unittest.mock import patch, MagicMock

from gmail.telegram import handle_drivesocial_command


class TestTelegramDrivesocialCommand(unittest.TestCase):
    """Test per handle_drivesocial_command."""

    @patch("drive_social_apply.run_drive_social_apply")
    def test_handle_drivesocial_command_success(self, mock_run_apply):
        """Verifica che il comando chiami run_drive_social_apply con i parametri corretti."""
        mock_run_apply.return_value = "✅ Pubblicazione completata: 2 video, 1 short"

        result = handle_drivesocial_command()

        mock_run_apply.assert_called_once_with(
            prioritize_translations=True,
            include_youtube=True
        )
        self.assertEqual(result, "✅ Pubblicazione completata: 2 video, 1 short")

    @patch("drive_social_apply.run_drive_social_apply")
    def test_handle_drivesocial_command_exception(self, mock_run_apply):
        """Verifica la gestione degli errori nel comando."""
        mock_run_apply.side_effect = RuntimeError("Errore di rete")

        result = handle_drivesocial_command()

        self.assertIn("Errore durante l'esecuzione di /drivesocial", result)
        self.assertIn("Errore di rete", result)

    @patch("drive_social_apply.run_drive_social_apply")
    def test_handle_drivesocial_command_with_update_context(self, mock_run_apply):
        """Verifica che il comando accetti parametri update e context (compatibilità python-telegram-bot)."""
        mock_run_apply.return_value = "OK"
        mock_update = MagicMock()
        mock_context = MagicMock()

        result = handle_drivesocial_command(update=mock_update, context=mock_context)

        mock_run_apply.assert_called_once_with(
            prioritize_translations=True,
            include_youtube=True
        )
        self.assertEqual(result, "OK")


if __name__ == "__main__":
    unittest.main()

