import re
from dataclasses import dataclass
from typing import Optional

TRUSTED_BRANDS = {
    "pc_hardware": [
        "beelink", "minisforum", "gmktec", "chuwi", "firebat", "bmax",
        "aoostar", "geekom", "lenovo", "asus", "msi", "gigabyte", "amd",
        "intel", "ugreen", "baseus", "anker", "logitech", "keychron", "koorui"
    ],
    "machinery_tools": [
        "vevor", "creality", "anycubic", "bambu", "xtool", "sculpfun",
        "atomstack", "ortur", "twotrees", "fnirsi", "uni-t", "hilda", "dekopro"
    ]
}

TECH_SPECS_PATTERN = re.compile(
    r"(ryzen\s*[3579]\s*\d{4}[a-z]*|i[3579]-\d{4,5}[a-z]*|n95|n97|n100|n150|"
    r"16gb|32gb|64gb|512gb|1tb|2tb|ddr5|ddr4|nvme|rtx\s*\d{4}|"
    r"cnc|laser|watt|\d+w|oled|144hz|165hz|240hz|4k)",
    re.IGNORECASE
)

TRAP_KEYWORDS = re.compile(
    r"(barebone|sin\s*ram|without\s*ram|no\s*ram|only\s*case|solo\s*funda|"
    r"bracket\s*only|cable\s*only|repuesto|replacement\s*part)",
    re.IGNORECASE
)


@dataclass
class ProductCandidate:
    platform: str
    product_id: str
    title: str
    current_price_cop: float
    previous_price_cop: float
    commission_rate: float
    sales_count: int
    rating_pct: float
    product_url: str
    category: str = "pc_hardware"


def evaluate_competitive_product(item: ProductCandidate) -> dict:
    title_lower = item.title.lower()
    reasons = []
    score = 0

    commission_cop = round(item.current_price_cop * item.commission_rate, 0)

    if TRAP_KEYWORDS.search(item.title):
        return {
            "approved": False,
            "score": 0,
            "commission_cop": commission_cop,
            "brand": None,
            "specs": [],
            "tier": "REJECTED_TRAP",
            "reasons": ["Variante incompleta o accesorio anzuelo (barebone/sin RAM/repuesto)"]
        }

    detected_brand: Optional[str] = None
    all_brands = TRUSTED_BRANDS["pc_hardware"] + TRUSTED_BRANDS["machinery_tools"]
    for brand in all_brands:
        if re.search(rf"\b{re.escape(brand)}\b", title_lower):
            detected_brand = brand.upper()
            score += 25
            reasons.append(f"Marca verificada: {detected_brand}")
            break

    if not detected_brand:
        reasons.append("Marca genérica o no reconocida (requiere mayor tracción)")

    specs_found = list({m.group(0).upper() for m in TECH_SPECS_PATTERN.finditer(item.title)})
    if len(specs_found) >= 2:
        score += 20
        reasons.append(f"Ficha técnica clara: {', '.join(specs_found[:4])}")
    elif len(specs_found) == 1:
        score += 10
        reasons.append(f"Referencia parcial: {specs_found[0]}")
    else:
        reasons.append("Sin especificaciones técnicas claras en el título")

    if item.sales_count >= 100:
        score += 25
        reasons.append(f"Alta demanda comprobada ({item.sales_count} ventas)")
    elif item.sales_count >= 15:
        score += 18
        reasons.append(f"Ventas validadas ({item.sales_count} ventas)")
    elif item.sales_count >= 5 and item.current_price_cop >= 1_000_000:
        score += 12
        reasons.append(f"Tracción aceptable para ticket alto ({item.sales_count} ventas)")
    else:
        score -= 15
        reasons.append(f"Pocas ventas ({item.sales_count}) - riesgo de baja conversión")

    if item.rating_pct >= 95.0:
        score += 15
        reasons.append(f"Excelente reputación ({item.rating_pct:.1f}%)")
    elif item.rating_pct >= 90.0:
        score += 8
        reasons.append(f"Buena reputación ({item.rating_pct:.1f}%)")
    else:
        score -= 20
        reasons.append(f"Reputación baja ({item.rating_pct:.1f}%)")

    if commission_cop >= 300_000:
        score += 25
        reasons.append(f"Comisión TOP: ~${commission_cop:,.0f} COP ({item.commission_rate*100:.1f}%)")
    elif commission_cop >= 120_000:
        score += 15
        reasons.append(f"Comisión alta: ~${commission_cop:,.0f} COP ({item.commission_rate*100:.1f}%)")
    elif commission_cop >= 40_000:
        score += 5
        reasons.append(f"Comisión media: ~${commission_cop:,.0f} COP")
    else:
        score -= 10
        reasons.append(f"Comisión baja: ~${commission_cop:,.0f} COP")

    approved = score >= 60 and commission_cop >= 80_000
    tier = "DIAMOND_HOT" if (approved and commission_cop >= 250_000) else ("COMPETITIVE" if approved else "DISCARD")

    return {
        "approved": approved,
        "score": max(0, min(100, score)),
        "commission_cop": commission_cop,
        "brand": detected_brand or "GENÉRICA",
        "specs": specs_found,
        "tier": tier,
        "reasons": reasons
    }
