"""Shared provider registry for both the UI and the CLI."""

from backend.src.jobcrawler.crawlers.morgan_stanley import MorganStanleyCrawler

from .crawlers.microsoft import MicrosoftCrawler
from .crawlers.oracle import OracleCrawler
from .crawlers.amazon import AmazonCrawler
from .crawlers.jpmorgan import JPMorganCrawler
from .crawlers.goldman_sachs import GoldmanSachsCrawler
from .crawlers.amex import AmexCrawler
from .crawlers.walmart import WalmartCrawler
from .crawlers.visa import VisaCrawler
from .crawlers.adobe import AdobeCrawler
from .crawlers.atlassian import AtlassianCrawler
from .crawlers.uber import UberCrawler
from .crawlers.servicenow import ServiceNowCrawler
from .crawlers.meta import MetaCrawler
from .crawlers.wells_fargo import WellsFargoCrawler
from .crawlers.rippling import RipplingCrawler
from .crawlers.mastercard import MastercardCrawler
from .crawlers.netflix import NetflixCrawler
from .crawlers.ebay import EbayCrawler
from .crawlers.stripe import StripeCrawler
from .crawlers.airbnb import AirbnbCrawler
from .crawlers.walmart_workday import WalmartWorkdayCrawler
# from .crawlers.anotherairbnb import AnotherAirbnbCrawler

CRAWLERS = {
    "microsoft": MicrosoftCrawler,
    "oracle": OracleCrawler,
    "amazon": AmazonCrawler,
    "jpmorgan": JPMorganCrawler,
    "goldman_sachs": GoldmanSachsCrawler,
    "amex": AmexCrawler,
    "walmart": WalmartCrawler,
    "visa": VisaCrawler,
    "adobe": AdobeCrawler,
    "atlassian": AtlassianCrawler,
    "uber": UberCrawler,
    "servicenow": ServiceNowCrawler,
    "meta": MetaCrawler,
    "wells_fargo": WellsFargoCrawler,
    "rippling": RipplingCrawler,
    "mastercard": MastercardCrawler,
    "netflix": NetflixCrawler,
    "ebay": EbayCrawler,
    "stripe": StripeCrawler,
    "airbnb": AirbnbCrawler,
    "morgan_stanley": MorganStanleyCrawler,
    # "anotherairbnb": AnotherAirbnbCrawler,
    "walmart_workday": WalmartWorkdayCrawler,
}
COMPANY_NAMES = {
    "microsoft": "Microsoft", "oracle": "Oracle", "amazon": "Amazon",
    "jpmorgan": "JPMorgan", "goldman_sachs": "Goldman Sachs",
    "amex": "American Express", "walmart": "Walmart",
    "visa": "Visa", "adobe": "Adobe", "atlassian": "Atlassian", "uber": "Uber",
    "servicenow": "ServiceNow", "meta": "Meta", "wells_fargo": "Wells Fargo",
    "rippling": "Rippling", "mastercard": "Mastercard", "netflix": "Netflix",
    "ebay": "eBay", "stripe": "Stripe", "airbnb": "Airbnb", 
    "morgan_stanley": "Morgan Stanley", "walmart_workday": "Walmart Workday",
    # "anotherairbnb": "Another Airbnb",
}
