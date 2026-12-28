import unittest
from datetime import date, timedelta
from unittest.mock import patch, MagicMock

import requests
from twilio.base.exceptions import TwilioRestException

from stock_service import StockAlertService


class TestStockAlertService(unittest.TestCase):
    def setUp(self):
        """Set up a fresh instance of the service for each test with dummy credentials."""
        self.service = StockAlertService(
            stock_symbol="TSLA",
            company_name="Tesla Inc",
            threshold=5.0,
            articles_limit=3,
        )
        # Manually inject fake keys so tests don't rely on your actual .env file
        self.service.stock_api_key = "FAKE_STOCK_KEY"
        self.service.news_api_key = "FAKE_NEWS_KEY"
        self.service.twilio_account_sid = "FAKE_SID"
        self.service.twilio_token = "FAKE_TOKEN"
        self.service.twilio_from = "+1234567890"
        self.service.twilio_to = "+0987654321"

    @patch("stock_service.requests.get")
    def test_check_price_change_success(self, mock_get):
        """Test that price differences are calculated correctly."""
        # Create a fake JSON response that mimics Alpha Vantage
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "Time Series (Daily)": {
                "2023-10-10": {"4. close": "210.00"},  # Yesterday
                "2023-10-09": {"4. close": "200.00"},  # Day Before
            }
        }
        mock_get.return_value = mock_response

        diff_percent, trend, current_price = self.service.check_price_change()

        # 210 - 200 = 10. (10 / 200) * 100 = 5%
        self.assertEqual(diff_percent, 5.0)
        self.assertEqual(trend, "🔺")
        self.assertEqual(current_price, 210.00)

    @patch("stock_service.requests.get")
    def test_check_price_change_fall(self, mock_get):
        """Test that a fall is also measured from the older price."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "Time Series (Daily)": {
                "2023-10-10": {"4. close": "95.00"},
                "2023-10-09": {"4. close": "100.00"},
            }
        }
        mock_get.return_value = mock_response

        diff_percent, trend, _ = self.service.check_price_change()

        self.assertEqual(diff_percent, -5.0)
        self.assertEqual(trend, "🔻")

    @patch("stock_service.requests.get")
    def test_check_price_change_api_limit(self, mock_get):
        """Test that the service correctly raises an error if the API limit is hit."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "Note": "Thank you for using Alpha Vantage! Our standard API call frequency is 25 calls per day."
        }
        mock_get.return_value = mock_response

        with self.assertRaises(ValueError) as context:
            self.service.check_price_change()

        self.assertTrue("AlphaVantage API Error/Limit" in str(context.exception))

    @patch("stock_service.requests.get")
    def test_fetch_news_success(self, mock_get):
        """Test that news articles are parsed correctly."""
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "articles": [
                {"title": "Test Headline 1", "description": "Test Brief 1"},
                {"title": "Test Headline 2", "description": "Test Brief 2"},
            ]
        }
        mock_get.return_value = mock_response

        articles = self.service.fetch_news()

        self.assertEqual(len(articles), 2)
        self.assertEqual(articles[0]["title"], "Test Headline 1")

        # Only recent English news should be requested, newest first
        params = mock_get.call_args[1]["params"]
        self.assertEqual(params["language"], "en")
        self.assertEqual(params["sortBy"], "publishedAt")
        self.assertEqual(
            params["from"], (date.today() - timedelta(days=7)).isoformat()
        )

    @patch("stock_service.Client")
    def test_send_sms_alerts(self, mock_twilio_client):
        """Test that Twilio client is called with the correct formatted messages."""
        # Set up the mock Twilio messages.create method
        mock_messages = MagicMock()
        mock_twilio_client.return_value.messages = mock_messages

        articles = [{"title": "Big News", "description": "Stocks go up."}]

        # Execute the function
        sent_count = self.service.send_sms_alerts(articles, 5.5, "🔺")
        self.assertEqual(sent_count, 1)

        # Verify that Twilio's create method was called exactly once
        mock_messages.create.assert_called_once()

        # Inspect the arguments it was called with
        call_args = mock_messages.create.call_args[1]
        self.assertEqual(call_args["from_"], "+1234567890")
        self.assertEqual(call_args["to"], "+0987654321")
        self.assertIn("TSLA: 🔺5.5%", call_args["body"])
        self.assertIn("Big News", call_args["body"])

    @patch("stock_service.Client")
    def test_send_sms_alerts_counts_only_sent_texts(self, mock_twilio_client):
        """Test that a failed text is not counted as sent."""
        mock_twilio_client.return_value.messages.create.side_effect = [
            MagicMock(),
            TwilioRestException(400, "uri", "Invalid number"),
        ]
        articles = [
            {"title": "One", "description": "First"},
            {"title": "Two", "description": "Second"},
        ]

        self.assertEqual(self.service.send_sms_alerts(articles, 5.5, "🔺"), 1)

    @patch("stock_service.requests.get")
    def test_errors_never_show_api_keys(self, mock_get):
        """Test that keys are hidden when a service is offline or refuses us."""
        for fetch in (self.service.check_price_change, self.service.fetch_news):
            url = "https://example.com/?apikey=FAKE_STOCK_KEY&apiKey=FAKE_NEWS_KEY"
            refused = requests.Response()
            refused.status_code = 401
            refused.url = url

            for outcome in (requests.ConnectionError(url), refused):
                with self.subTest(fetch=fetch.__name__, outcome=type(outcome).__name__):
                    mock_get.side_effect = [outcome]
                    with self.assertRaises(requests.RequestException) as context:
                        fetch()
                    self.assertNotIn("FAKE_", str(context.exception))

    @patch("stock_service.requests.get")
    def test_price_service_message_hides_key(self, mock_get):
        """Test that a key repeated back by the price service is hidden."""
        mock_get.return_value.json.return_value = {
            "Note": "Limit reached for API key FAKE_STOCK_KEY."
        }

        with self.assertRaises(ValueError) as context:
            self.service.check_price_change()

        self.assertNotIn("FAKE_STOCK_KEY", str(context.exception))


if __name__ == "__main__":
    unittest.main()
