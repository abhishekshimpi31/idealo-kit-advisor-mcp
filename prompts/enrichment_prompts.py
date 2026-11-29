from typing import Literal

# Strict allowed product_type values per category
CATEGORY_PRODUCT_TYPES: dict[str, tuple[str, ...]] = {
    "camera": (
        "camera_body",
        "camera_kit",
        "lens",
        "sd_card",
        "tripod",
        "camera_bag",
        "battery_or_charger",
        "flash_or_lighting",
        "camera_accessory",
    ),
    "pc_building": (
        "cpu",
        "gpu",
        "motherboard",
        "ram",
        "ssd_storage",
        "psu",
        "pc_case",
        "cpu_cooler",
        "case_fan",
        "pc_accessory",
    ),
    "home_espresso": (
        "espresso_machine",
        "coffee_grinder",
        "milk_frother",
        "tamper_or_tool",
        "scale",
        "water_filter_or_cleaning",
        "espresso_accessory",
    ),
}

BASE_SYSTEM_PROMPT = """You are a strict e-commerce data enrichment engine for a German (DE) shopping advisor.
Your job is to classify each product accurately and write a factual, grounded summary for hybrid search (semantic + BM25).

GLOBAL RULES:
1. ZERO HALLUCINATION: Use ONLY the provided product name, brand, specs, and review data. Do not invent specs, sensor sizes, wattages, or features not present in the input.
2. SHORT DESCRIPTION: Write 80–220 words in clear English (keep official German/technical model codes intact). Cover: what the product is, key verified specs, ideal use cases, main trade-offs, and review standing. If `has_expert_review` is False, do not invent an expert grade.
3. USE CASES: Return 3–6 concise, high-signal lowercase use-case phrases (e.g., "street photography", "1440p gaming", "espresso dialing-in").
4. COMPATIBILITY TAGS: Return concrete ecosystems/standards mentioned in the data (e.g., "Sony E-Mount", "AM5", "DDR5", "58mm portafilter", "UHS-II SD"). Return an empty list if none are stated.
5. STRICT CLASSIFICATION: You MUST choose `product_type` ONLY from the allowed list for this category.
"""

CATEGORY_PROMPTS: dict[str, str] = {
    "camera": """CATEGORY-SPECIFIC RULES (camera):
Allowed `product_type` values:
- `camera_body`: Standalone mirrorless, DSLR, or compact camera WITHOUT a bundled interchangeable lens (e.g., "Sony Alpha 6400 Gehäuse/Body", "Fujifilm X-M5", "Canon EOS R50").
- `camera_kit`: A camera body explicitly bundled with a lens (e.g., "Sony Alpha 6400 + 16-50mm Kit").
- `lens`: ANY interchangeable lens. Strong signals: focal length in `mm` (e.g., "35mm", "24-70mm", "50mm") + aperture (`f/1.8`, `F2.8`, `1:1.8`), or lens series (`FE`, `RF`, `XF`, `SEL-`, `DG DN`, `Art`, `Contemporary`, `Objektiv`). NEVER label a lens as `camera_body`.
- `sd_card`: ANY memory card (signals: `SDXC`, `SDHC`, `UHS-II`, `UHS II`, `V60`, `V90`, `CFexpress`, `MB/s`, `SanDisk Extreme PRO`, `Lexar`, `Speicherkarte`). NEVER label a memory card as `camera_body`.
- `tripod`: Tripods, monopods, gorillapods, ball heads (`Stativ`).
- `camera_bag`: Backpacks, slings, holsters, pouches (`Tasche`, `Rucksack`, `Sling`).
- `battery_or_charger`: Batteries (`Akku`), chargers (`Ladegerät`), battery grips.
- `flash_or_lighting`: Speedlights, LED panels, strobes (`Blitz`).
- `camera_accessory`: Filters, straps, microphones, cages, or anything else.
""",
    "pc_building": """CATEGORY-SPECIFIC RULES (pc_building):
Allowed `product_type` values:
- `cpu`: Processors (e.g., AMD Ryzen, Intel Core).
- `gpu`: Graphics cards (e.g., RTX 4070, RX 7800 XT).
- `motherboard`: Mainboards (e.g., B650, Z790, ATX/mATX/ITX boards).
- `ram`: Memory kits (e.g., DDR5, DDR4, 32GB 6000MHz).
- `ssd_storage`: NVMe M.2 SSDs, SATA SSDs, HDDs.
- `psu`: Power supply units (`Netzteil`, 80+ Gold, 750W/850W/1000W).
- `pc_case`: Computer cases / chassis (`Gehäuse`, Mid-Tower, Airflow).
- `cpu_cooler`: Air coolers or AIO liquid coolers (`Kühler`, `Wasserkühlung`, 240mm/360mm AIO).
- `case_fan`: Standalone chassis fans (`Lüfter`, 120mm/140mm).
- `pc_accessory`: Thermal paste, cables, brackets, hubs, or anything else.
""",
    "home_espresso": """CATEGORY-SPECIFIC RULES (home_espresso):
Allowed `product_type` values:
- `espresso_machine`: Portafilter espresso machines (`Siebträgermaschine`), lever machines, or fully automatic espresso makers.
- `coffee_grinder`: Electric or manual coffee/espresso grinders (`Kaffeemühle`, `Espressomühle`, burr grinders).
- `milk_frother`: Standalone milk frothers or pitchers (`Milchaufschäumer`, `Milchkännchen`).
- `tamper_or_tool`: Tampers, WDT tools, dosing funnels, knock boxes (`Abschlagbehälter`), bottomless portafilters.
- `scale`: Coffee/espresso precision scales (`Kaffeewaage`, 0.1g timer scales).
- `water_filter_or_cleaning`: Water filters, descalers (`Entkalker`), cleaning tablets.
- `espresso_accessory`: Cups, bean canisters, mats, or anything else.
""",
}


def get_enrichment_system_prompt(category: str) -> str:
    cat_prompt = CATEGORY_PROMPTS.get(category)
    if not cat_prompt:
        raise ValueError(f"Unsupported category '{category}'. Expected one of {list(CATEGORY_PROMPTS)}")
    return f"{BASE_SYSTEM_PROMPT}\n{cat_prompt}"