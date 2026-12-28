import os
from datetime import date, timedelta
import requests
from typing import List, Tuple
from twilio.rest import Client
from twilio.base.exceptions import TwilioRestException

class StockAlertService:
    STOCK_ENDPOINT = "https://www.alphavantage.co/query"
    NEWS_ENDPOINT = "https://newsapi.org/v2/everything"

    def __init__(self, stock_symbol: str, company_name: str, threshold: float = 5.0, articles_limit: int = 3):
        self.stock_symbol = stock_symbol
        self.company_name = company_name
        self.threshold = threshold
        self.articles_limit = articles_limit
        
        # Keys
        self.stock_api_key = os.environ.get("STOCK_API_KEY")
        self.news_api_key = os.environ.get("NEWS_API_KEY")
        self.twilio_account_sid = os.environ.get("TWILIO_ACCOUNT_SID")
        self.twilio_token = os.environ.get("TWILIO_AUTH_TOKEN")
        self.twilio_from = os.environ.get("TWILIO_PHONE_NUMBER")
        self.twilio_to = os.environ.get("MY_PHONE_NUMBER")

    def _get_json(self, url: str, params: dict, service_name: str) -> dict:
        """Requests data, with simple errors that never include the API key."""
        try:
            response = requests.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except requests.HTTPError as e:
            message = (
                f"The {service_name} service returned an error (code {e.response.status_code}). "
                "Check your API key, or try again later."
            )
        except requests.RequestException:
            message = f"Could not reach the {service_name} service. Check your internet and try again."

        # Raised here, outside "except", so the original error (which has the key) is dropped
        raise requests.RequestException(message)

    def check_price_change(self) -> Tuple[float, str, float]:
        """Returns difference percentage, trend symbol, and latest price."""
        params = {
            "function": "TIME_SERIES_DAILY",
            "symbol": self.stock_symbol,
            "apikey": self.stock_api_key,
        }

        data = self._get_json(self.STOCK_ENDPOINT, params, "price")

        if "Error Message" in data or "Note" in data:
            message = data.get("Error Message") or data.get("Note")
            if self.stock_api_key:
                message = message.replace(self.stock_api_key, "[hidden]")
            raise ValueError(f"AlphaVantage API Error/Limit: {message}")

        time_series = data.get("Time Series (Daily)", {})
        if not time_series:
            raise ValueError("Time series data missing from response.")

        # Extract the last two days
        data_list = list(time_series.values())
        yesterday_close = float(data_list[0]["4. close"])
        day_before_close = float(data_list[1]["4. close"])

        difference = yesterday_close - day_before_close
        trend = "🔺" if difference > 0 else "🔻"
        diff_percent = round((difference / day_before_close) * 100, 2)

        return diff_percent, trend, yesterday_close

    def fetch_news(self) -> List[dict]:
        """Fetches English news from the last 7 days, newest first."""
        params = {
            "apiKey": self.news_api_key,
            "q": self.company_name,
            "language": "en",
            "from": (date.today() - timedelta(days=7)).isoformat(),
            "sortBy": "publishedAt",
            "pageSize": self.articles_limit,
        }
        return self._get_json(self.NEWS_ENDPOINT, params, "news").get("articles", [])

    def send_sms_alerts(self, articles: List[dict], diff_percent: float, trend: str) -> int:
        """Texts each article via Twilio and returns how many texts were sent."""
        if not articles:
            return 0

        client = Client(self.twilio_account_sid, self.twilio_token)
        sent_count = 0
        
        for article in articles:
            body = (
                f"{self.stock_symbol}: {trend}{abs(diff_percent)}%\n"
                f"Headline: {article.get('title')}\n"
                f"Brief: {article.get('description')}"
            )
            try:
                message = client.messages.create(
                    body=body,
                    from_=self.twilio_from,
                    to=self.twilio_to,
                )
                sent_count += 1
                print(f"Alert sent successfully: SID {message.sid}")
            except (TwilioRestException, requests.RequestException) as e:
                print(f"Failed to send SMS: {e}")

        return sent_count

    def run_monitor(self) -> None:
        """Main execution flow."""
        try:
            diff_percent, trend, current_price = self.check_price_change()
            print(f"{self.stock_symbol} moved {trend} {abs(diff_percent)}% (Current: ${current_price})")

            if abs(diff_percent) > self.threshold:
                print(f"Threshold of {self.threshold}% exceeded. Fetching news...")
                articles = self.fetch_news()
                sent_count = self.send_sms_alerts(articles, diff_percent, trend)
                print(f"{sent_count} of {len(articles)} texts sent.")
            else:
                print("Price change is below threshold. No alerts sent.")
                
        except requests.RequestException as e:
            print(f"Network error occurred: {e}")
        except Exception as e:
            print(f"An error occurred: {e}")