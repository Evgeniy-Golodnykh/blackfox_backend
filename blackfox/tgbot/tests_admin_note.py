from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings


@override_settings(TELEGRAM_NOTIFY_CHAT_ID='-100')
class AdminNoteTests(SimpleTestCase):

    @mock.patch('tgbot.management.commands.admin_note.send_message',
                return_value='sent')
    def test_stdin_to_the_admin_chat_monospaced(self, send):
        with mock.patch('sys.stdin', StringIO('Mem: 3900 <1 GB>\n')):
            call_command('admin_note', '--title', 'Сервер',
                         stdout=StringIO())
        chat, body = send.call_args[0]
        self.assertEqual(chat, '-100')
        self.assertEqual(body,
                         '<b>Сервер</b>\n<pre>Mem: 3900 &lt;1 GB&gt;</pre>')
        self.assertTrue(send.call_args[1]['html'])
