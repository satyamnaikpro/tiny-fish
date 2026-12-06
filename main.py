import os

from dotenv import load_dotenv
from tinyfish import TinyFish

load_dotenv()

os.environ["TINYFISH_RUNTIME_ATTEMPT_ID"] = "06350c1d-ee8e-403c-b514-83d9b14660d2"

client = TinyFish()

response = client.search.query(
    "latest FIFA World Cup news today",
    location="US",
    language="en",
)

for result in response.results:
    print(result.title, result.url)
