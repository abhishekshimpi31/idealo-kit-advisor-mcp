from typing import Literal
from pydantic import BaseModel, Field

ProductType = Literal[
    "camera_body",
    "lens",
    "sd_card",
    "camera_bag",
    "cpu",
    "gpu",
    "motherboard",
    "ram",
    "ssd",
    "psu",
    "espresso_machine",
    "grinder",
    "coffee_scale",
    "tamper",
    "milk_pitcher",
    "accessory",
    "other",
]


class ProductEnrichment(BaseModel):
    brand: str = Field(description="Normalized brand name, e.g., Sony, AMD, Sage, Eureka.")
    product_type: ProductType = Field(description="Strict product type classification.")
    use_cases: list[str] = Field(
        description="3 to 6 concise English use-case tags, e.g., ['street photography', 'travel', 'low light']."
    )
    compatibility_tags: list[str] = Field(
        description="Explicit compatibility tags found in specs, e.g., ['Sony E-Mount'], ['AM5', 'DDR5'], ['58mm']. Empty list if none."
    )
    short_description: str = Field(
        description="Factual English product description grounded strictly in the input data (max 350 words)."
    )