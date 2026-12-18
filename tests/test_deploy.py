import io
import unittest
from unittest.mock import patch

from deploy.check_token import normalize, validate


class TokenCheck(unittest.TestCase):
    def test_normalization(self):
        for value in ("abc.def-ghi", " Bot abc.def-ghi\n", '"abc.def-ghi"'):
            self.assertEqual(normalize(value), "abc.def-ghi")
        for value in ("", "DISCORD_TOKEN=example", "abc\ndef"):
            with self.assertRaises(SystemExit):
                normalize(value)

    @patch("deploy.check_token.http.client.HTTPSConnection")
    def test_verification(self, connection):
        client = connection.return_value
        response = io.BytesIO(b'{"bot":true}')
        client.getresponse.return_value = response
        response.status = 200
        validate("dummy")
        client.request.assert_called_once()
        self.assertEqual(client.request.call_args.kwargs["headers"]["Authorization"], "Bot dummy")
        for status in (401, 429, 503):
            response.status = status
            with self.assertRaises(SystemExit) as caught:
                validate("dummy")
            self.assertNotIn("dummy", str(caught.exception))
