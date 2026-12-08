"""Static, fictional content for ``scripts/seed_realistic.py``.

Every company, person, client and phone number here is invented for local QA. The
store names (Leroy Merlin, Point P, Cedeo, ...) are the public building-supply chains
a French renovation company really buys from; they only appear as expense suppliers.

Worker phones use the +33 6 39 98 xx xx block that ARCEP reserves for fiction, so no
real subscriber can ever be reached or matched. Persona phones are the +33 6 00 00 02 0x
test numbers the QA brief asks for (login code 424242 on the local stack only).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

TODAY = date(2026, 12, 8)
DATA_START = date(2026, 9, 1)
DATA_END = date(2026, 12, 7)
# French public holidays on weekdays inside the window (no site works that day).
HOLIDAYS = {date(2026, 11, 11)}

# ---------------------------------------------------------------------------
# Companies and personas
# ---------------------------------------------------------------------------

COMPANY_A = {
    "key": "A",
    "legal_name": "Xây Dựng Minh An",
    "address": "18 rue Gabriel Péri, 94400 Vitry-sur-Seine",
    "siret": "91234567800018",
    "tva_number": "FR41912345678",
    "iban": "FR7630006000011234567890189",
    "default_payment_terms": "Paiement à 30 jours par virement bancaire. Acompte de 30 % à la commande.",
    "prefix_override": "XDMA",
    "locale": "vi",
}
COMPANY_B = {
    "key": "B",
    "legal_name": "Rénovation Lumière",
    "address": "7 avenue du Général de Gaulle, 94300 Vincennes",
    "siret": "93456789100025",
    "tva_number": "FR77934567891",
    "default_payment_terms": "Paiement à réception de facture.",
    "prefix_override": "RLUM",
    "locale": "vi",
}
OWN_COMPANY_NAMES = (COMPANY_A["legal_name"], COMPANY_B["legal_name"])

# key -> (display name, phone, company A role)
PERSONAS = {
    "owner": ("Trần Minh Quân", "+33600000200", "admin"),
    "admin2": ("Lê Thu Hà", "+33600000201", "admin"),
    "manager": ("Nguyễn Văn Hùng", "+33600000202", "manager"),
    "manager_fr": ("Pierre Lefèvre", "+33600000203", "manager"),
    "member": ("Phạm Đức Long", "+33600000204", "member"),
}

# ---------------------------------------------------------------------------
# Labor roles (the two defaults "Thợ chính" / "Thợ phụ" come with the company)
# ---------------------------------------------------------------------------

EXTRA_ROLES_A = [
    ("Chef d'équipe", "#7C3AED"),
    ("Thợ hồ", "#B45309"),
    ("Thợ điện", "#F59E0B"),
    ("Thợ nước", "#0EA5E9"),
    ("Thợ sơn", "#EC4899"),
    ("Thợ ốp lát", "#14B8A6"),
    ("Thợ mộc", "#84CC16"),
]
EXTRA_ROLES_B = [
    ("Chef d'équipe", "#7C3AED"),
    ("Peintre", "#EC4899"),
    ("Plombier", "#0EA5E9"),
    ("Carreleur", "#F59E0B"),
    ("Électricien", "#10B981"),
]

# ---------------------------------------------------------------------------
# Projects.  name "" = the site is known by its address only.
# crew_size is a target; start/end bound the attendance window.
# ---------------------------------------------------------------------------

PROJECTS_A = [
    {
        "key": "vitry",
        "name": "Nhà 5 – Vitry",
        "address": "5 rue Auber, 94400 Vitry-sur-Seine",
        "budget": 185000,
        "budget_source": "Devis signé + avenant cuisine",
        "start": date(2026, 9, 1),
        "end": None,
        "manager": "manager",
        "client": ("M. et Mme Garnier", "5 rue Auber\n94400 Vitry-sur-Seine", "famille.garnier@example.com"),
        "kind": "maison",
        "invoice_prefix": "VIT",
    },
    {
        "key": "ivry",
        "name": "",
        "address": "27 rue Marat, 94200 Ivry-sur-Seine",
        "budget": 112000,
        "budget_source": "Devis signé",
        "start": date(2026, 9, 1),
        "end": None,
        "manager": "manager",
        "client": ("Mme Sophie Lemaire", "27 rue Marat, apt 32\n94200 Ivry-sur-Seine", "s.lemaire@example.com"),
        "kind": "appartement",
        "invoice_prefix": None,
    },
    {
        "key": "montreuil",
        "name": "Montreuil – Boulangerie",
        "address": "12 rue de Paris, 93100 Montreuil",
        "budget": 92000,
        "budget_source": "Devis signé (local commercial)",
        "start": date(2026, 10, 5),
        "end": None,
        "planned_days": 110,
        "manager": "manager_fr",
        "client": (
            "Les Délices de Montreuil SARL",
            "12 rue de Paris\n93100 Montreuil",
            "contact@delices-montreuil.example.com",
        ),
        "kind": "commerce",
        "invoice_prefix": "MTR",
    },
    {
        "key": "creteil",
        "name": "",
        "address": "41 avenue du Général Leclerc, 94000 Créteil",
        "budget": 88000,
        "budget_source": "Devis signé",
        "start": date(2026, 9, 1),
        "end": date(2026, 11, 6),
        "manager": "manager",
        "client": ("M. Rachid Benali", "41 avenue du Général Leclerc\n94000 Créteil", "r.benali@example.com"),
        "kind": "appartement",
        "invoice_prefix": None,
    },
    {
        "key": "vincennes",
        "name": "Appart Vincennes",
        "address": "8 rue de Fontenay, 94300 Vincennes",
        "budget": 120000,
        "budget_source": "Devis signé",
        "start": date(2026, 9, 7),
        "end": None,
        "planned_days": 130,
        "manager": "manager_fr",
        "client": (
            "M. et Mme Delaunay",
            "8 rue de Fontenay, 3e étage\n94300 Vincennes",
            "delaunay.famille@example.com",
        ),
        "kind": "appartement",
        "invoice_prefix": "VIN",
    },
    {
        "key": "saintmaur",
        "name": "Saint-Maur – Pavillon",
        "address": "33 avenue Foch, 94100 Saint-Maur-des-Fossés",
        "budget": 240000,
        "budget_source": "Devis signé + extension",
        "start": date(2026, 9, 1),
        "end": None,
        "manager": "manager",
        "client": ("M. Olivier Chevalier", "33 avenue Foch\n94100 Saint-Maur-des-Fossés", "o.chevalier@example.com"),
        "kind": "extension",
        "invoice_prefix": "STM",
    },
    {
        "key": "nanterre",
        "name": "",
        "address": "15 rue des Fontenelles, 92000 Nanterre",
        "budget": 56000,
        "budget_source": "Vote AG copropriété",
        "start": date(2026, 9, 1),
        "end": date(2026, 10, 16),
        "manager": None,
        "client": ("SDC 15 rue des Fontenelles", "c/o Syndic Bellevue Gestion\n92000 Nanterre", "syndic@example.com"),
        "kind": "facade",
        "invoice_prefix": None,
    },
    {
        "key": "boulogne",
        "name": "Boulogne – Duplex",
        "address": "60 rue de Silly, 92100 Boulogne-Billancourt",
        "budget": 150000,
        "budget_source": "Devis signé",
        "start": date(2026, 11, 3),
        "end": None,
        "planned_days": 160,
        "manager": None,
        "client": ("Mme Claire Vasseur", "60 rue de Silly\n92100 Boulogne-Billancourt", "claire.vasseur@example.com"),
        "kind": "appartement",
        "invoice_prefix": "BOU",
    },
    {
        "key": "fontenay",
        "name": "",
        "address": "4 allée des Tilleuls, 94120 Fontenay-sous-Bois",
        "budget": 18000,
        "budget_source": "Devis signé",
        "start": date(2026, 11, 17),
        "end": None,
        "planned_days": 40,
        "manager": None,
        "client": ("M. Thierry Masson", "4 allée des Tilleuls\n94120 Fontenay-sous-Bois", "t.masson@example.com"),
        "kind": "peinture",
        "invoice_prefix": None,
    },
]

PROJECTS_B = [
    {
        "key": "paris11",
        "name": "Studio Paris 11",
        "address": "22 rue Oberkampf, 75011 Paris",
        "budget": 34000,
        "budget_source": "Devis signé",
        "start": date(2026, 10, 12),
        "end": None,
        "planned_days": 75,
        "manager": None,
        "client": ("Mme Inès Royer", "22 rue Oberkampf\n75011 Paris", "ines.royer@example.com"),
        "kind": "appartement",
        "invoice_prefix": "P11",
    },
    {
        "key": "levallois",
        "name": "",
        "address": "9 rue Jean Jaurès, 92300 Levallois-Perret",
        "budget": 41000,
        "budget_source": "Devis signé",
        "start": date(2026, 11, 9),
        "end": None,
        "planned_days": 90,
        "manager": None,
        "client": ("M. Paul-Henri Dumas", "9 rue Jean Jaurès\n92300 Levallois-Perret", "ph.dumas@example.com"),
        "kind": "appartement",
        "invoice_prefix": None,
    },
]

# Which company-A sites each manager runs (the brief: Hùng 4 sites, Pierre 2).
MANAGER_SITES = {
    "manager": ["vitry", "ivry", "creteil", "saintmaur"],
    "manager_fr": ["montreuil", "vincennes"],
    "member": ["vitry", "saintmaur"],
}

# ---------------------------------------------------------------------------
# Workers.  (name, role, daily rate, phone or None, schedule)
# schedule: list of (site key, first day, last day) segments, or "float" for the
# trade specialists who rotate between sites week by week.
# ---------------------------------------------------------------------------

D = date


def _p(n: int) -> str:
    return f"06 39 98 {n // 100:02d} {n % 100:02d}"


WORKERS_A = [
    # Vitry crew
    ("Nguyễn Văn Tâm", "Chef d'équipe", 210, _p(101), [("vitry", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Trần Quốc Bảo", "Thợ chính", 170, _p(102), [("vitry", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Lê Văn Phúc", "Thợ chính", 165, None, [("vitry", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Phạm Minh Tuấn", "Thợ phụ", 110, _p(104), [("vitry", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Bùi Văn Lực", "Thợ phụ", 100, None, [("vitry", D(2026, 9, 1), D(2026, 10, 30))]),  # left end of October
    (
        "Hoàng Văn Sơn",
        "Thợ hồ",
        160,
        _p(106),
        [("vitry", D(2026, 9, 1), D(2026, 11, 13)), ("boulogne", D(2026, 11, 16), D(2026, 12, 7))],
    ),
    # Ivry crew
    ("Dương Minh Trí", "Thợ chính", 160, _p(111), [("ivry", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Lý Văn Hòa", "Thợ phụ", 105, None, [("ivry", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Mai Xuân Trường", "Thợ phụ", 95, _p(113), [("ivry", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Phan Thanh Nam", "Thợ chính", 155, None, [("ivry", D(2026, 9, 1), D(2026, 12, 7))]),
    (
        "Karim Haddad",
        "Thợ chính",
        165,
        _p(115),
        [("ivry", D(2026, 9, 1), D(2026, 10, 9)), ("montreuil", D(2026, 10, 12), D(2026, 12, 7))],
    ),
    # Créteil crew (finished 6 Nov, then Boulogne)
    (
        "Đinh Văn Cường",
        "Chef d'équipe",
        205,
        _p(121),
        [("creteil", D(2026, 9, 1), D(2026, 11, 6)), ("boulogne", D(2026, 11, 9), D(2026, 12, 7))],
    ),
    (
        "Hồ Văn Lâm",
        "Thợ phụ",
        100,
        None,
        [("creteil", D(2026, 9, 1), D(2026, 11, 6)), ("boulogne", D(2026, 11, 9), D(2026, 12, 7))],
    ),
    (
        "Nguyễn Hữu Lộc",
        "Thợ chính",
        160,
        _p(123),
        [("creteil", D(2026, 9, 1), D(2026, 11, 6)), ("fontenay", D(2026, 11, 17), D(2026, 12, 7))],
    ),
    (
        "Đặng Quang Vinh",
        "Thợ ốp lát",
        175,
        _p(124),
        [("creteil", D(2026, 9, 14), D(2026, 11, 6)), ("boulogne", D(2026, 11, 9), D(2026, 12, 7))],
    ),
    # Vincennes crew (Pierre)
    ("Mathieu Perrin", "Chef d'équipe", 220, _p(131), [("vincennes", D(2026, 9, 7), D(2026, 12, 7))]),
    ("Thomas Girard", "Thợ mộc", 185, _p(132), [("vincennes", D(2026, 9, 7), D(2026, 12, 7))]),
    ("Kévin Robin", "Thợ phụ", 115, None, [("vincennes", D(2026, 9, 7), D(2026, 12, 7))]),
    ("Lâm Quốc Việt", "Thợ chính", 165, _p(134), [("vincennes", D(2026, 9, 7), D(2026, 12, 7))]),
    ("Châu Minh Nhật", "Thợ phụ", 100, None, [("vincennes", D(2026, 9, 7), D(2026, 12, 7))]),
    ("Manuel Sousa", "Thợ chính", 170, _p(136), [("vincennes", D(2026, 9, 7), D(2026, 12, 7))]),
    # Saint-Maur crew (largest)
    ("Trịnh Công Danh", "Thợ mộc", 170, _p(141), [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    ("João Pereira", "Thợ hồ", 175, _p(142), [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Paulo Gonçalves", "Thợ hồ", 165, None, [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Phạm Văn Toàn", "Thợ hồ", 155, _p(144), [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Trần Văn Kiên", "Thợ phụ", 95, None, [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Võ Thành Đạt", "Thợ phụ", 110, _p(146), [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Huỳnh Văn Nghĩa", "Thợ chính", 150, None, [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    ("Mehmet Yilmaz", "Thợ hồ", 160, _p(148), [("saintmaur", D(2026, 9, 21), D(2026, 12, 7))]),
    ("Tiago Fernandes", "Thợ phụ", 120, None, [("saintmaur", D(2026, 9, 1), D(2026, 12, 7))]),
    # Nanterre façade crew (finished mid-October, then Montreuil / Boulogne)
    (
        "Yannick Bertin",
        "Thợ hồ",
        170,
        _p(151),
        [("nanterre", D(2026, 9, 1), D(2026, 10, 16)), ("montreuil", D(2026, 10, 19), D(2026, 12, 7))],
    ),
    (
        "Kiều Văn Hưng",
        "Thợ hồ",
        150,
        None,
        [("nanterre", D(2026, 9, 1), D(2026, 10, 16)), ("montreuil", D(2026, 10, 19), D(2026, 12, 7))],
    ),
    (
        "Adrian Popescu",
        "Thợ chính",
        160,
        _p(153),
        [("nanterre", D(2026, 9, 1), D(2026, 10, 16)), ("boulogne", D(2026, 11, 3), D(2026, 12, 7))],
    ),
    (
        "Bogdan Ionescu",
        "Thợ phụ",
        110,
        None,
        [("nanterre", D(2026, 9, 1), D(2026, 10, 16)), ("boulogne", D(2026, 11, 3), D(2026, 12, 7))],
    ),
    (
        "Sérgio Lopes",
        "Thợ phụ",
        115,
        _p(155),
        [("nanterre", D(2026, 9, 1), D(2026, 10, 16)), ("saintmaur", D(2026, 10, 19), D(2026, 12, 7))],
    ),
    (
        "Moussa Diallo",
        "Thợ phụ",
        105,
        None,
        [("nanterre", D(2026, 9, 1), D(2026, 10, 16)), ("montreuil", D(2026, 10, 19), D(2026, 12, 7))],
    ),
    # Montreuil shop (Pierre) — joined by Nanterre people above
    ("Rui Carvalho", "Thợ ốp lát", 180, _p(161), [("montreuil", D(2026, 10, 5), D(2026, 12, 7))]),
    ("Nicolas Faure", "Thợ sơn", 160, _p(162), [("montreuil", D(2026, 11, 2), D(2026, 12, 7))]),
    ("Đàm Văn Tiến", "Thợ chính", 155, None, [("montreuil", D(2026, 10, 5), D(2026, 12, 7))]),
    # Boulogne (from 3 Nov)
    (
        "Hà Văn Chiến",
        "Thợ phụ",
        100,
        None,
        [("ivry", D(2026, 9, 1), D(2026, 10, 30)), ("boulogne", D(2026, 11, 3), D(2026, 12, 7))],
    ),
    (
        "Quách Minh Tú",
        "Thợ ốp lát",
        170,
        _p(172),
        [("saintmaur", D(2026, 9, 1), D(2026, 10, 30)), ("boulogne", D(2026, 11, 16), D(2026, 12, 7))],
    ),
    # Fontenay painters (from 17 Nov) — before that on other sites
    (
        "Ngô Văn Thắng",
        "Thợ sơn",
        150,
        _p(181),
        [("vitry", D(2026, 10, 19), D(2026, 11, 13)), ("fontenay", D(2026, 11, 17), D(2026, 12, 7))],
    ),
    (
        "Nguyễn Thị Lan",
        "Thợ sơn",
        130,
        _p(182),
        [("ivry", D(2026, 10, 5), D(2026, 11, 13)), ("fontenay", D(2026, 11, 17), D(2026, 12, 7))],
    ),
    ("Đoàn Văn Quý", "Thợ sơn", 135, None, [("vincennes", D(2026, 10, 26), D(2026, 12, 7))]),
    (
        "Cao Minh Hiếu",
        "Thợ sơn",
        140,
        None,
        [("creteil", D(2026, 10, 12), D(2026, 11, 6)), ("fontenay", D(2026, 11, 17), D(2026, 12, 7))],
    ),
    # The member persona: Vitry, with some weeks at Saint-Maur
    (
        "Phạm Đức Long",
        "Thợ chính",
        150,
        None,
        [
            ("vitry", D(2026, 9, 1), D(2026, 10, 9)),
            ("saintmaur", D(2026, 10, 12), D(2026, 10, 30)),
            ("vitry", D(2026, 11, 2), D(2026, 12, 7)),
        ],
    ),
    # New hire mid-November
    ("Nguyễn Công Hậu", "Thợ phụ", 95, _p(191), [("saintmaur", D(2026, 11, 17), D(2026, 12, 7))]),
    # Trade specialists rotating between sites
    ("Đỗ Thanh Hải", "Thợ điện", 190, _p(201), "float"),
    ("Tạ Quang Huy", "Thợ điện", 180, _p(202), "float"),
    ("Julien Moreau", "Thợ điện", 200, _p(203), "float"),
    ("Trương Minh Khoa", "Thợ điện", 175, None, "float"),
    ("Vũ Đình Khánh", "Thợ nước", 185, _p(205), "float"),
    ("Lương Văn Đức", "Thợ nước", 175, None, "float"),
    ("Damien Roux", "Thợ nước", 200, _p(207), "float"),
    ("La Quang Thái", "Thợ nước", 180, _p(208), "float"),
    ("Lê Hoàng Anh", "Thợ ốp lát", 165, _p(209), "float"),
    ("Youssef Amrani", "Thợ ốp lát", 170, None, "float"),
    ("Tô Văn Hậu", "Thợ mộc", 160, _p(211), "float"),
    ("Nguyễn Đức Thịnh", "Thợ phụ", 100, None, "float"),
    ("Phùng Văn Tài", "Thợ phụ", 95, None, "float"),
    ("Nguyễn Văn Bình", "Thợ phụ", 90, _p(214), "float"),
]

# Workers who stop working for the company (deactivated after their last day).
LEFT_COMPANY_A = {"Bùi Văn Lực"}
# Hired late: created in the app on this date.
HIRED_LATE_A = {"Nguyễn Công Hậu": date(2026, 11, 16)}

# Dated rate changes: (worker, effective date, new daily rate)
RATE_CHANGES_A = [
    ("Phạm Minh Tuấn", date(2026, 11, 1), 120),
    ("Mai Xuân Trường", date(2026, 10, 1), 105),
    ("Trần Quốc Bảo", date(2026, 11, 1), 180),
    ("Hồ Văn Lâm", date(2026, 11, 1), 110),
    ("Kévin Robin", date(2026, 10, 1), 125),
    ("Đặng Quang Vinh", date(2026, 9, 15), 180),  # backdated raise agreed at hiring
    ("Phạm Đức Long", date(2026, 11, 1), 160),
]

# One worker paid more than he earned in a month, next to a month left unpaid, on one site:
# the case behind the owner's wages rule (2026-10-18: each month stands alone, an overpaid
# month is not netted against an unpaid one). October is fully paid by the seed's own pay
# run; the cash advance below comes on top of it. November on that site stays unpaid (the
# seed's November roll for him): the seed checks both before adding anything.


@dataclass(frozen=True)
class OverpaidMonth:
    site: str
    worker: str
    month: tuple[int, int]  # (year, month) paid more than earned
    unpaid_month: tuple[int, int]  # (year, month) earned and not paid
    advance: float
    advance_day: date
    description: str
    note: str  # str.format(advance=..., salary=...)
    unpaid_note: str


OVERPAID_MONTH_A = OverpaidMonth(
    site="vitry",
    worker="Hoàng Văn Sơn",
    month=(2026, 10),
    unpaid_month=(2026, 11),
    advance=500.0,
    advance_day=date(2026, 10, 16),
    description="Ứng lương tháng 10/2026 (tiền mặt, gửi về quê)",
    note=(
        "Ứng {advance:.0f} € tiền mặt ngày 16/10, lương tháng 10 vẫn chuyển đủ {salary:.0f} € "
        "→ tháng 10 trả dư {advance:.0f} €."
    ),
    unpaid_note="Tháng 11 ở Vitry (2–13/11) chưa trả — chờ client chuyển tiền đợt tới.",
)

# Several photos taken on the same day (an end-of-day progress round), so the photo grids
# show full rows instead of one picture per date. (site, persona, day, [(hour, minute, caption)])
SAME_DAY_PHOTOS: list[tuple[str, str, date, list[tuple[int, int, str]]]] = [
    (
        "vitry",
        "manager",
        date(2026, 12, 3),
        [
            # The day the living room is tiled (the Vitry chat photo "Phòng khách đang lát gạch").
            (16, 2, "Phòng khách: lát xong 40 m² gạch"),
            (16, 4, "Phòng khách: cắt gạch quanh chân cột"),
            (16, 6, "Hành lang: chuẩn bị nền, mai lát tiếp"),
            (16, 11, "Bếp: lắp xong tủ bếp dưới"),
            (16, 15, "Bếp: chờ đo mặt đá"),
        ],
    ),
    (
        "boulogne",
        "owner",
        date(2026, 12, 4),
        [
            (10, 20, "Vách placo phòng ngủ tầng trên đã dựng"),
            (10, 23, "Đi dây điện âm tường phòng khách"),
            (10, 26, "Hộp âm tường ổ cắm khu bếp"),
            (10, 31, "Ống thoát nước phòng tắm tầng trên"),
        ],
    ),
]

WORKERS_B = [
    ("Lucas Fontaine", "Chef d'équipe", 210, _p(301), [("paris11", D(2026, 10, 12), D(2026, 12, 7))]),
    (
        "Antoine Mercier",
        "Thợ chính",
        175,
        _p(302),
        [("paris11", D(2026, 10, 12), D(2026, 11, 6)), ("levallois", D(2026, 11, 9), D(2026, 12, 7))],
    ),
    ("Hugo Lambert", "Peintre", 160, None, [("paris11", D(2026, 11, 2), D(2026, 12, 7))]),
    ("Nguyễn Văn Phát", "Thợ chính", 160, _p(304), [("levallois", D(2026, 11, 9), D(2026, 12, 7))]),
    ("Trần Minh Đức", "Thợ phụ", 100, None, [("paris11", D(2026, 10, 12), D(2026, 12, 7))]),
    ("Carlos Ribeiro", "Plombier", 190, _p(306), [("levallois", D(2026, 11, 9), D(2026, 12, 7))]),
    ("Samir Kaci", "Thợ phụ", 110, None, [("levallois", D(2026, 11, 9), D(2026, 12, 7))]),
    (
        "Rui Carvalho",
        "Carreleur",
        180,
        _p(308),
        [("paris11", D(2026, 11, 2), D(2026, 11, 20)), ("levallois", D(2026, 11, 23), D(2026, 12, 7))],
    ),
    (
        "Mathieu Girard",
        "Électricien",
        195,
        _p(309),
        [("paris11", D(2026, 10, 14), D(2026, 10, 30)), ("levallois", D(2026, 11, 16), D(2026, 12, 4))],
    ),
]

# ---------------------------------------------------------------------------
# Day descriptions per kind of site (VI as the owner's team types them; Pierre's
# sites in French).
# ---------------------------------------------------------------------------

DAY_TEXTS_VI = {
    "interior": {
        "early": [
            "Đập tường ngăn phòng khách, dọn xà bần",
            "Tháo dỡ bếp cũ và gạch nền tầng 1",
            "Đục tường đi ống nước phòng tắm",
            "Chở 2 benne xà bần, dọn sạch chantier",
            "Cắt sàn, gia cố dầm sàn tầng 1",
            "Tháo trần cũ, kiểm tra dầm gỗ",
            "Đục rãnh đi dây điện phòng ngủ",
        ],
        "mid": [
            "Dựng rail + montant placo tầng 2",
            "Đi dây điện phòng ngủ 1 và 2",
            "Lắp ống PER nước nóng/lạnh phòng tắm",
            "Bắn placo trần hành lang",
            "Đặt bông thủy tinh tường ngoài",
            "Lắp tableau électrique, kiểm tra différentiel",
            "Thợ điện kéo dây xong tầng trệt",
            "Chờ Point P giao BA13, anh em làm bande joint",
            "Đổ chape sàn phòng khách",
        ],
        "late": [
            "Lát gạch 60x60 phòng khách",
            "Ốp faïence phòng tắm tầng 1",
            "Trét enduit lần 2, chà nhám",
            "Sơn lót toàn bộ tầng trệt",
            "Sơn hoàn thiện phòng ngủ",
            "Lắp WC treo và lavabo",
            "Lắp bếp, kiểm tra nước",
            "Lắp ổ cắm, công tắc, đèn spot",
            "Dọn dẹp, chuẩn bị nghiệm thu với client",
        ],
    },
    "extension": {
        "early": [
            "Đào móng extension, đổ bê tông lót",
            "Đổ bê tông móng phần mở rộng",
            "Xây tường parpaing phần extension",
            "Đặt thép chờ, đổ chaînage tường extension",
            "Tháo dỡ bếp cũ nhà chính, dọn xà bần",
            "Đập tường ngăn phòng khách nhà chính",
        ],
        "mid": [
            "Dựng charpente gỗ extension",
            "Lợp ngói mái extension",
            "Đặt écran sous-toiture + liteau",
            "Dựng rail + montant placo tầng 2 nhà chính",
            "Đi dây điện extension",
            "Lắp ống PER phòng tắm nhà chính",
            "Đổ chape sàn extension",
        ],
        "late": [
            "Lắp baie coulissante 3 cánh",
            "Cách nhiệt tường extension 120 mm",
            "Bắn placo extension, bande joint",
            "Lát gạch sàn extension",
            "Sơn hoàn thiện phòng khách nhà chính",
            "Lắp ổ cắm, đèn spot extension",
        ],
    },
    "facade": {
        "early": [
            "Dựng giàn giáo mặt tiền",
            "Che chắn cửa sổ, ban công, lối đi chung",
            "Xịt rửa áp lực cao mặt tiền",
        ],
        "mid": [
            "Xử lý vết nứt, trám mastic",
            "Đắp enduit lớp 1 mặt đường",
            "Đắp enduit monocouche mặt sân",
            "Chà gai enduit (gratté) mặt đường",
        ],
        "late": [
            "Sơn lại lan can sắt ban công",
            "Tháo giàn giáo phía sân",
            "Vệ sinh mặt tiền, nghiệm thu với syndic",
        ],
    },
    "peinture": {
        "early": [
            "Che chắn sàn và đồ đạc, lessivage tường",
            "Trám lỗ, bả matít phòng khách",
            "Bả matít hành lang + phòng ngủ",
        ],
        "mid": [
            "Sơn lót trần + tường phòng khách",
            "Chà nhám sàn gỗ phòng ngủ",
            "Sơn trần 2 lớp mat",
        ],
        "late": [
            "Sơn hoàn thiện tường velours",
            "Đánh vecni sàn gỗ lớp 2",
            "Tháo che chắn, dọn dẹp, client kiểm tra",
        ],
    },
}
DAY_TEXTS_FR = {
    "interior": {
        "early": [
            "Démolition cloisons séjour, évacuation gravats",
            "Dépose cuisine et revêtements de sol",
            "Saignées pour plomberie salle de bains",
            "Protection des parties communes, benne posée",
        ],
        "mid": [
            "Pose rails et montants placo chambres",
            "Passage des gaines électriques",
            "Alimentation PER salle de bains",
            "Plaques BA13 plafond couloir",
            "Pose tableau électrique, tests différentiel",
            "Chape séjour coulée",
        ],
        "late": [
            "Pose carrelage 60x60 séjour",
            "Faïence salle de bains, joints demain",
            "Enduit deuxième passe et ponçage",
            "Peinture finition chambres",
            "Pose cuisine, raccordements",
            "Appareillage électrique, spots",
            "Nettoyage, réception avec le client prévue",
        ],
    },
    "commerce": {
        "early": [
            "Curage complet du local, benne enlevée",
            "Dépose ancien carrelage et faux plafond",
            "Saignées pour réseaux eau du laboratoire",
            "Création ouverture vitrine, pose IPN",
        ],
        "mid": [
            "Passage des gaines électriques ERP",
            "Réseaux eau et évacuations du laboratoire",
            "Faux plafond dalles 60x60 boutique",
            "Chape du laboratoire coulée",
            "Carrelage antidérapant R11 laboratoire",
        ],
        "late": [
            "Peinture lessivable laboratoire",
            "Pose vitrine aluminium",
            "Raccordement four et chambre froide",
            "Nettoyage avant passage de la commission de sécurité",
        ],
    },
}

ENTRY_NOTES_VI = [
    "Nghỉ sớm 15h đi khám bệnh",
    "Đi mua vật tư buổi chiều",
    "Làm thêm đổ bê tông",
    "Ở lại chờ Point P giao hàng",
    "Chở xà bần ra déchetterie",
    "Đến trễ 1 tiếng (RER trễ)",
    "Làm thứ 7 bù",
    "Sửa lại ống thoát nước",
]
ENTRY_NOTES_FR = [
    "Parti à 15h (rendez-vous médical)",
    "Achat matériaux l'après-midi",
    "Resté pour la livraison",
    "Arrivé en retard (RER)",
]

# ---------------------------------------------------------------------------
# Labor calendar activities: what happened on site that day besides the crew's
# work (deliveries, hired equipment, visits, inspections).  Several per day are
# allowed; the web calendar shows the first two titles in the day cell.
# ---------------------------------------------------------------------------

ACTIVITY_DELIVERY = {
    "vi": ["{store} giao hàng lúc {hour}: {items}", "Nhận hàng {store} ({hour}) – {items}"],
    "fr": ["Livraison {store} à {hour} : {items}", "Réception livraison {store} ({hour}) — {items}"],
}
# Service expense line -> (vi, fr) calendar title.
ACTIVITY_SERVICES = {
    "Location échafaudage roulant (semaine)": (
        "Kiloutou giao giàn giáo lăn (thuê 1 tuần)",
        "Échafaudage roulant Kiloutou livré (1 semaine)",
    ),
    "Location bétonnière (1 jour)": ("Thuê máy trộn bê tông Kiloutou 1 ngày", "Bétonnière Kiloutou (1 jour)"),
    "Location marteau-piqueur (2 jours)": (
        "Thuê búa đục Kiloutou 2 ngày – đục nền",
        "Marteau-piqueur Kiloutou (2 jours) pour le piquage",
    ),
    "Location mini-pelle (1 jour)": ("Mini-pelle Kiloutou – đào móng", "Mini-pelle Kiloutou : terrassement"),
    "Location benne 10 m³ + évacuation gravats": (
        "Benne Express đặt thùng xà bần 10 m³",
        "Pose d'une benne 10 m³ (Benne Express)",
    ),
    "Rotation benne 8 m³": ("Benne Express đổi thùng xà bần", "Rotation de la benne (Benne Express)"),
    "Diagnostic amiante avant travaux": (
        "Diag Habitat 94 đến làm diagnostic amiante",
        "Diagnostic amiante (Diag Habitat 94)",
    ),
}
ACTIVITY_START = {
    "vi": "Khởi công – họp với khách tại công trình",
    "fr": "Démarrage du chantier — réunion avec le client",
}
ACTIVITY_HANDOVER = {
    "vi": "Bàn giao công trình cho khách, ký biên bản nghiệm thu",
    "fr": "Réception des travaux avec le client, PV signé",
}
# Kind of job -> event group.
ACTIVITY_GROUP = {
    "maison": "interior",
    "appartement": "interior",
    "commerce": "interior",
    "extension": "exterior",
    "facade": "exterior",
    "peinture": "peinture",
}
# Everyday events: language -> "all" (any job, any phase) or group -> phase -> titles.
ACTIVITY_EVENTS = {
    "vi": {
        "all": [
            "Khách ghé xem công trình lúc 17h",
            "Anh Quân ghé công trình buổi sáng",
            "Chị Hà qua chụp ảnh tiến độ gửi khách",
            "Hàng xóm phàn nàn tiếng ồn – bắt đầu làm từ 8h30",
            "Họp với khách tại công trình 18h",
        ],
        "interior": {
            "early": ["Cắt nước buổi sáng để đổi ống chính", "Đục tường, xà bần đổ xuống benne"],
            "mid": ["Cắt điện cả ngày để đi lại dây", "Đo lại kích thước bếp với khách"],
            "late": ["Khách chọn màu sơn với chị Hà", "Consuel đến kiểm tra điện", "Tổng vệ sinh trước khi bàn giao"],
        },
        "exterior": {
            "early": ["Dựng giàn giáo", "Bureau de contrôle kiểm tra cốt thép trước khi đổ bê tông"],
            "mid": ["Mưa – nghỉ sớm lúc 15h", "Đổ bê tông – xe bơm đến lúc 8h"],
            "late": ["Mưa cả buổi sáng, chiều làm tiếp", "Tháo giàn giáo"],
        },
        "peinture": {
            "early": ["Khách chọn màu sơn tại nhà"],
            "mid": ["Khách ghé xem lớp sơn lót"],
            "late": ["Khách nghiệm thu từng phòng"],
        },
    },
    "fr": {
        "all": [
            "Visite du client à 17h",
            "Passage de M. Quân sur le chantier",
            "Point d'avancement avec le client, photos envoyées",
            "Voisin mécontent du bruit — démarrage à 8h30",
            "Réunion de chantier avec l'architecte à 10h",
        ],
        "interior": {
            "early": ["Coupure d'eau le matin pour reprendre l'arrivée", "Protection des parties communes vérifiée"],
            "mid": ["Coupure d'électricité toute la journée (reprise des circuits)", "Prise de cotes pour la cuisine"],
            "late": ["Choix des teintes avec la cliente", "Passage du Consuel", "Nettoyage de fin de chantier"],
        },
        "exterior": {
            "early": ["Montage de l'échafaudage"],
            "mid": ["Pluie : arrêt à 15h"],
            "late": ["Démontage de l'échafaudage"],
        },
        "peinture": {
            "early": ["Choix des teintes chez le client"],
            "mid": ["Le client passe voir la sous-couche"],
            "late": ["Réception pièce par pièce avec le client"],
        },
    },
}

# ---------------------------------------------------------------------------
# Expense catalogue: store -> (items, address).  Item: (description, unit price HT, unit qty range)
# ---------------------------------------------------------------------------

STORES = {
    "Leroy Merlin": (
        "Leroy Merlin Ivry-sur-Seine, 1 rue Ernest Renan, 94200 Ivry-sur-Seine",
        [
            ("Plaque de plâtre BA13 250x120", 9.90, (10, 60)),
            ("Rail R48 3 m", 4.20, (10, 40)),
            ("Montant M48 3 m", 5.10, (10, 50)),
            ("Laine de verre GR32 100 mm (rouleau)", 38.90, (2, 10)),
            ("Enduit de lissage 25 kg", 21.50, (1, 6)),
            ("Bande à joint papier 150 m", 6.90, (1, 4)),
            ("Vis TTPC 25 mm (boîte 1000)", 14.90, (1, 3)),
            ("Primaire d'accrochage 5 L", 29.90, (1, 3)),
            ("Bâche de protection 4x5 m", 6.50, (2, 6)),
            ("Sacs à gravats (lot de 10)", 9.90, (1, 5)),
            ("Silicone sanitaire blanc", 7.90, (2, 6)),
            ("Spot LED encastrable", 8.90, (4, 16)),
            ("Mitigeur lavabo", 59.90, (1, 2)),
        ],
    ),
    "Point P": (
        "Point P Vitry, 120 avenue Rouget de Lisle, 94400 Vitry-sur-Seine",
        [
            ("Ciment CEM II 35 kg", 9.80, (5, 30)),
            ("Sable 0/4 (big bag)", 62.00, (1, 3)),
            ("Parpaing creux 20x20x50", 1.65, (50, 300)),
            ("Fer à béton HA10 6 m", 6.90, (10, 40)),
            ("Treillis soudé ST25", 32.00, (2, 10)),
            ("Plaque BA13 hydro", 13.40, (6, 30)),
            ("Gravier 4/10 (big bag)", 68.00, (1, 3)),
            ("Linteau béton 1,40 m", 18.50, (1, 4)),
        ],
    ),
    "Cedeo": (
        "Cedeo Créteil, 6 rue des Mèches, 94000 Créteil",
        [
            ("Tube PER 16 nu (couronne 50 m)", 39.00, (1, 4)),
            ("Raccord à compression 16", 4.80, (6, 30)),
            ("Collecteur 4 départs", 54.00, (1, 2)),
            ("WC suspendu + bâti", 289.00, (1, 2)),
            ("Receveur extra-plat 90x90", 189.00, (1, 1)),
            ("Mitigeur thermostatique douche", 149.00, (1, 2)),
            ("Tube multicouche 20 (couronne 50 m)", 79.00, (1, 2)),
            ("Évacuation PVC Ø40 (2 m)", 6.20, (2, 8)),
        ],
    ),
    "Castorama": (
        "Castorama Montreuil, 2 rue Kléber, 93100 Montreuil",
        [
            ("Câble R2V 3G2,5 (50 m)", 79.00, (1, 4)),
            ("Gaine ICTA 20 (100 m)", 34.90, (1, 4)),
            ("Tableau électrique 3 rangées", 119.00, (1, 1)),
            ("Disjoncteur 16 A", 8.90, (4, 16)),
            ("Interrupteur différentiel 40 A 30 mA", 54.90, (1, 3)),
            ("Prise 2P+T", 4.90, (6, 30)),
            ("Boîte d'encastrement", 0.89, (10, 50)),
            ("Interrupteur va-et-vient", 5.90, (4, 12)),
        ],
    ),
    "Brico Dépôt": (
        "Brico Dépôt Valenton, ZAC du Val Pompadour, 94460 Valenton",
        [
            ("Carrelage grès cérame 60x60 (m²)", 21.90, (10, 60)),
            ("Faïence 30x60 blanche (m²)", 16.90, (8, 30)),
            ("Mortier colle C2 25 kg", 17.90, (3, 15)),
            ("Joint carrelage gris 5 kg", 12.50, (1, 4)),
            ("Croisillons 3 mm (sachet)", 3.50, (2, 6)),
            ("Profilé de finition alu", 6.90, (2, 10)),
        ],
    ),
    "Gedimat": (
        "Gedimat Saint-Maur, 54 boulevard de Créteil, 94100 Saint-Maur-des-Fossés",
        [
            ("Bois de charpente 63x175 (ml)", 7.80, (20, 80)),
            ("Tuile mécanique", 1.95, (100, 400)),
            ("Écran sous-toiture (rouleau 75 m²)", 89.00, (1, 3)),
            ("Panneau OSB 18 mm", 24.50, (5, 20)),
        ],
    ),
    "Würth": (
        "Würth Proxi Shop Ivry, 9 rue Molière, 94200 Ivry-sur-Seine",
        [
            ("Chevilles + vis (assortiment)", 29.90, (1, 3)),
            ("Disques à tronçonner 125 mm (x10)", 24.50, (1, 3)),
            ("Mousse expansive pistolable", 9.90, (2, 6)),
            ("Forets SDS (jeu)", 39.00, (1, 1)),
        ],
    ),
    "Tollens": (
        "Tollens Vincennes, 30 rue de Montreuil, 94300 Vincennes",
        [
            ("Peinture acrylique velours 15 L", 129.00, (1, 4)),
            ("Sous-couche universelle 15 L", 89.00, (1, 3)),
            ("Enduit garnissant 15 kg", 39.00, (1, 4)),
            ("Rouleau anti-goutte 180 mm", 14.90, (2, 4)),
        ],
    ),
}
# Rental / services suppliers (materials_services, "service" lines).
# Bulk orders delivered to site, paid from the company account (prices HT).
BULK_ORDERS = {
    "Point P": {
        "early": [
            ("Plaque BA13 standard 250x120", 8.90, (40, 140)),
            ("Montant M48 3 m", 3.95, (60, 180)),
            ("Rail R48 3 m", 3.20, (30, 90)),
            ("Laine de verre GR32 100 mm (rouleau)", 38.50, (8, 30)),
            ("Ciment CEM II 35 kg (palette)", 9.40, (30, 70)),
            ("Parpaing creux 20x20x50", 1.45, (200, 600)),
            ("Bande à joint + enduit 25 kg", 16.90, (6, 20)),
        ],
        "mid": [
            ("Carrelage grès cérame 60x60 (m²)", 29.90, (20, 90)),
            ("Colle carrelage C2 S1 25 kg", 21.50, (12, 45)),
            ("Faïence 30x60 blanc mat (m²)", 24.90, (15, 50)),
            ("Mortier de chape 25 kg", 7.80, (40, 120)),
            ("Plaque BA13 hydro 250x120", 13.40, (10, 40)),
        ],
    },
    "Gedimat": {
        "early": [
            ("Bois de charpente sapin 75x225 (ml)", 14.20, (30, 90)),
            ("Panneau OSB 3 18 mm 250x125", 24.90, (10, 40)),
            ("Tuile mécanique terre cuite", 1.85, (300, 900)),
            ("Liteau sapin 27x40 (ml)", 0.95, (150, 400)),
            ("Écran sous-toiture HPV (rouleau 75 m²)", 118.00, (2, 5)),
        ],
        "mid": [
            ("Chape fluide anhydrite (m³, livrée pompée)", 165.00, (2, 6)),
            ("Isolant PSE 100 mm sol (m²)", 11.40, (30, 90)),
            ("Porte intérieure postformée 83 cm", 89.00, (2, 8)),
        ],
    },
    "Cedeo": {
        "mid": [
            ("Tube multicouche 16 mm (couronne 100 m)", 129.00, (1, 3)),
            ("Raccords à sertir multicouche (lot de 20)", 64.00, (2, 6)),
            ("Bâti-support WC + cuvette suspendue", 389.00, (1, 2)),
            ("Receveur extra-plat 90x120", 249.00, (1, 2)),
            ("Mitigeur thermostatique douche", 159.00, (1, 2)),
            ("Chauffe-eau thermodynamique 200 L", 1490.00, (1, 1)),
            ("Radiateur sèche-serviettes 500 W", 219.00, (1, 3)),
        ],
    },
    "Tollens": {
        "late": [
            ("Peinture velours blanc 15 L", 119.00, (4, 14)),
            ("Sous-couche universelle 15 L", 79.00, (2, 8)),
            ("Enduit de lissage pâte 25 kg", 28.00, (4, 12)),
            ("Peinture plafond mat 15 L", 96.00, (2, 8)),
        ],
    },
}
DELIVERY_FEES = {"Point P": 95.00, "Gedimat": 120.00, "Cedeo": 0.0, "Tollens": 45.00}

SERVICES = [
    (
        "Kiloutou",
        "Kiloutou Ivry, 15 quai Marcel Boyer, 94200 Ivry-sur-Seine",
        [
            ("Location échafaudage roulant (semaine)", 145.00),
            ("Location bétonnière (1 jour)", 45.00),
            ("Location marteau-piqueur (2 jours)", 98.00),
            ("Location mini-pelle (1 jour)", 239.00),
        ],
    ),
    (
        "Benne Express IDF",
        "ZI des Petits Carreaux, 94380 Bonneuil-sur-Marne",
        [
            ("Location benne 10 m³ + évacuation gravats", 390.00),
            ("Rotation benne 8 m³", 310.00),
        ],
    ),
    (
        "Diag Habitat 94",
        "3 rue du Moulin, 94000 Créteil",
        [
            ("Diagnostic amiante avant travaux", 380.00),
        ],
    ),
]
SERVICE_INDEX = {desc: (name, address, price) for name, address, offers in SERVICES for desc, price in offers}
# What each kind of job can plausibly hire (no mini-pelle in a flat, no skip for a paint job).
_INDOOR_SERVICES = {
    "Location échafaudage roulant (semaine)",
    "Location marteau-piqueur (2 jours)",
    "Location benne 10 m³ + évacuation gravats",
    "Rotation benne 8 m³",
    "Diagnostic amiante avant travaux",
}
SERVICES_FOR_KIND = {
    "maison": set(SERVICE_INDEX),
    "extension": set(SERVICE_INDEX),
    "facade": {
        "Location échafaudage roulant (semaine)",
        "Location bétonnière (1 jour)",
        "Location benne 10 m³ + évacuation gravats",
        "Rotation benne 8 m³",
        "Diagnostic amiante avant travaux",
    },
    "appartement": _INDOOR_SERVICES,
    "commerce": _INDOOR_SERVICES,
    "peinture": {"Location échafaudage roulant (semaine)"},
}
OTHER_COSTS = [
    ("Horodateur Ville de Vincennes", "Stationnement chantier (journée)", 18.00),
    ("Station TotalEnergies", "Carburant Renault Trafic", 82.50),
    ("Sanef", "Péage A4 aller-retour", 9.60),
    ("Boulangerie du coin", "Repas équipe (vendredi)", 64.00),
    ("ANTAI", "Amende stationnement camion", 35.00),
    ("Station TotalEnergies", "Carburant camion benne", 96.40),
]

# ---------------------------------------------------------------------------
# Billing (devis / factures) — French lines with sections ("category").
# ---------------------------------------------------------------------------

DEVIS_LINES = {
    "maison": [
        ("Démolition", "Dépose cloisons, cuisine et sols existants, évacuation", 1, 4800, 10),
        ("Plâtrerie", "Cloisons BA13 sur ossature 48, isolation laine de verre", 145, 52, 10),
        ("Plâtrerie", "Faux plafond BA13 + bandes et enduits", 92, 48, 10),
        ("Isolation", "Isolation combles perdus soufflée 300 mm", 85, 32, 5.5),
        ("Électricité", "Mise en conformité NF C 15-100, tableau + circuits", 1, 9800, 10),
        ("Plomberie", "Réseau PER/multicouche, évacuations, raccordements", 1, 6200, 10),
        ("Carrelage", "Fourniture et pose grès cérame 60x60", 78, 68, 10),
        ("Peinture", "Peinture murs et plafonds, 2 couches velours", 410, 24, 10),
    ],
    "appartement": [
        ("Démolition", "Dépose cuisine, salle de bains et revêtements", 1, 3200, 10),
        ("Plâtrerie", "Cloisons et doublages BA13", 64, 55, 10),
        ("Électricité", "Reprise complète de l'installation électrique", 1, 7400, 10),
        ("Plomberie", "Alimentation et évacuation cuisine + salle de bains", 1, 4600, 10),
        ("Salle de bains", "Douche à l'italienne, WC suspendu, meuble vasque", 1, 6900, 10),
        ("Sols", "Parquet contrecollé chêne posé flottant", 58, 62, 10),
        ("Peinture", "Peinture murs et plafonds, 2 couches", 260, 22, 10),
    ],
    "commerce": [
        ("Démolition", "Curage complet du local commercial", 1, 5200, 20),
        ("Gros œuvre", "Création ouverture et pose linteau", 1, 3900, 20),
        ("Électricité", "Installation électrique ERP + éclairage LED", 1, 12400, 20),
        ("Plomberie", "Réseau eau + évacuations laboratoire", 1, 5600, 20),
        ("Carrelage", "Carrelage antidérapant R11 laboratoire", 64, 74, 20),
        ("Peinture", "Peinture lessivable laboratoire et boutique", 310, 26, 20),
        ("Vitrine", "Fourniture et pose vitrine aluminium", 1, 8900, 20),
    ],
    "sdb_cuisine": [
        ("Salle de bains", "Dépose et évacuation salle de bains existante", 1, 950, 10),
        ("Salle de bains", "Receveur extra-plat, paroi, mitigeur thermostatique", 1, 2850, 10),
        ("Salle de bains", "Faïence murale 30x60 toute hauteur", 24, 72, 10),
        ("Cuisine", "Pose cuisine équipée fournie par le client", 1, 1650, 10),
        ("Cuisine", "Crédence + raccordements eau et électricité", 1, 1380, 10),
        ("Électricité", "Circuits spécialisés cuisine", 1, 1150, 10),
    ],
    "extension": [
        ("Gros œuvre", "Fondations et dallage extension 28 m²", 1, 18500, 10),
        ("Gros œuvre", "Murs parpaing et chaînages", 1, 14200, 10),
        ("Charpente", "Charpente bois et couverture tuiles", 1, 16800, 10),
        ("Menuiserie", "Baie coulissante aluminium 3 vantaux", 1, 6400, 10),
        ("Isolation", "Isolation thermique par l'intérieur 120 mm", 96, 46, 5.5),
        ("Électricité", "Électricité extension", 1, 4300, 10),
        ("Peinture", "Peinture extension", 140, 24, 10),
    ],
    "facade": [
        ("Échafaudage", "Montage, location et démontage échafaudage", 1, 7600, 10),
        ("Ravalement", "Nettoyage haute pression et traitement fissures", 420, 18, 10),
        ("Ravalement", "Enduit monocouche gratté", 420, 54, 10),
        ("Divers", "Protection menuiseries et nettoyage fin de chantier", 1, 1250, 10),
    ],
    "peinture": [
        ("Préparation", "Protection, lessivage et rebouchage", 1, 1450, 10),
        ("Peinture", "Peinture plafonds 2 couches mat", 96, 21, 10),
        ("Peinture", "Peinture murs 2 couches velours", 240, 23, 10),
        ("Sols", "Ponçage et vitrification parquet", 62, 34, 10),
    ],
}
# Sites whose budget is a main devis plus an avenant: (main kind, avenant kind, avenant share, issue, accept, line).
DEVIS_AVENANTS = {
    "vitry": (
        "maison",
        "sdb_cuisine",
        0.16,
        date(2026, 10, 12),
        date(2026, 10, 16),
        "Avenant n°1 — cuisine et salle d'eau de l'étage",
    ),
    "saintmaur": ("maison", "extension", 0.34, date(2026, 8, 14), date(2026, 8, 20), "Extension 28 m² côté jardin"),
}

PROSPECTS = [
    ("Mme Catherine Rolland", "11 quai de la Marne\n94340 Joinville-le-Pont", "sdb_cuisine"),
    ("SDC 14 rue Voltaire", "c/o Syndic Bellevue Gestion\n94140 Alfortville", "facade"),
    ("M. Bertrand Collin", "3 rue de Paris\n94220 Charenton-le-Pont", "sdb_cuisine"),
    ("M. et Mme Nguyễn", "19 avenue de Villeneuve-Saint-Georges\n94600 Choisy-le-Roi", "extension"),
    ("SARL Jardin de Jade", "102 avenue de Choisy\n75013 Paris", "commerce"),
    ("Mme Hélène Marchand", "7 villa des Lilas\n94130 Nogent-sur-Marne", "peinture"),
    ("M. Antoine Garnier", "48 rue Defrance\n94300 Vincennes", "appartement"),
]
TERMS_DEVIS = (
    "Devis valable 30 jours. Acompte de 30 % à la signature, solde à la réception des travaux. "
    "TVA à taux réduit applicable aux travaux de rénovation de logements de plus de 2 ans."
)
SIGNATURE_TEXT = "Bon pour accord — date et signature du client"

# ---------------------------------------------------------------------------
# Chiffrage (Dự toán) catalogue: poste -> articles (name, qty, unit, room key or None,
# [(store, unit price HT)] quotes; the first quote is selected).
# ---------------------------------------------------------------------------

CHIFFRAGE_ROOMS_VI = ["Phòng khách", "Bếp", "Phòng tắm tầng 1", "Phòng ngủ 1", "Phòng ngủ 2", "WC", "Hành lang"]
CHIFFRAGE_ROOMS_FR = ["Séjour", "Cuisine", "Salle de bains", "Chambre 1", "Chambre 2", "WC", "Entrée"]

CHIFFRAGE_POSTES = [
    (
        "Démolition / Phá dỡ",
        [
            ("Sacs à gravats (lot de 10)", 6, "lot", None, [("Leroy Merlin", 9.90), ("Brico Dépôt", 8.50)]),
            ("Location benne 10 m³", 2, "u", None, [("Kiloutou", 390.00)]),
            ("Bâche de protection 4x5 m", 8, "u", None, [("Leroy Merlin", 6.50), ("Castorama", 6.90)]),
        ],
    ),
    (
        "Plâtrerie / Placo",
        [
            ("Plaque BA13 250x120", 120, "u", 0, [("Point P", 8.95), ("Leroy Merlin", 9.90), ("Brico Dépôt", 8.40)]),
            ("Plaque BA13 hydro", 24, "u", 2, [("Point P", 13.40), ("Leroy Merlin", 14.90)]),
            ("Rail R48 3 m", 60, "u", None, [("Point P", 3.90), ("Leroy Merlin", 4.20)]),
            ("Montant M48 3 m", 140, "u", None, [("Point P", 4.75), ("Leroy Merlin", 5.10)]),
            ("Laine de verre GR32 100 mm", 85, "m²", 3, [("Leroy Merlin", 5.60), ("Point P", 5.20)]),
            ("Enduit de lissage 25 kg", 14, "sac", None, [("Leroy Merlin", 21.50), ("Tollens", 19.80)]),
            ("Bande à joint papier 150 m", 8, "rouleau", None, [("Leroy Merlin", 6.90)]),
        ],
    ),
    (
        "Électricité / Điện",
        [
            ("Câble R2V 3G2,5", 250, "ml", None, [("Castorama", 1.58), ("Leroy Merlin", 1.65)]),
            ("Gaine ICTA 20", 300, "ml", None, [("Castorama", 0.35), ("Leroy Merlin", 0.39)]),
            ("Tableau électrique 3 rangées", 1, "u", None, [("Castorama", 119.00), ("Leroy Merlin", 129.00)]),
            ("Disjoncteur 16 A", 14, "u", None, [("Castorama", 8.90), ("Leroy Merlin", 9.50)]),
            ("Prise 2P+T", 32, "u", None, [("Castorama", 4.90), ("Leroy Merlin", 5.20)]),
            ("Spot LED encastrable", 18, "u", 0, [("Leroy Merlin", 8.90), ("Castorama", 9.40)]),
        ],
    ),
    (
        "Plomberie / Nước",
        [
            ("Tube PER 16 nu", 100, "ml", None, [("Cedeo", 0.78), ("Leroy Merlin", 0.95)]),
            ("Raccord à compression 16", 24, "u", None, [("Cedeo", 4.80)]),
            ("WC suspendu + bâti", 2, "u", 5, [("Cedeo", 289.00), ("Leroy Merlin", 319.00)]),
            ("Receveur extra-plat 90x90", 1, "u", 2, [("Cedeo", 189.00), ("Brico Dépôt", 159.00)]),
            ("Mitigeur thermostatique douche", 1, "u", 2, [("Cedeo", 149.00), ("Leroy Merlin", 165.00)]),
        ],
    ),
    (
        "Carrelage / Ốp lát",
        [
            ("Carrelage grès cérame 60x60", 78, "m²", 0, [("Brico Dépôt", 21.90), ("Point P", 24.50)]),
            ("Faïence 30x60 blanche", 26, "m²", 2, [("Brico Dépôt", 16.90), ("Leroy Merlin", 19.90)]),
            ("Mortier colle C2 25 kg", 22, "sac", None, [("Brico Dépôt", 17.90), ("Point P", 16.40)]),
            ("Joint carrelage gris 5 kg", 5, "u", None, [("Brico Dépôt", 12.50)]),
        ],
    ),
    (
        "Peinture / Sơn",
        [
            ("Sous-couche universelle 15 L", 6, "u", None, [("Tollens", 89.00), ("Leroy Merlin", 94.00)]),
            ("Peinture acrylique velours 15 L", 9, "u", None, [("Tollens", 129.00), ("Leroy Merlin", 139.00)]),
            ("Rouleau anti-goutte 180 mm", 6, "u", None, [("Tollens", 14.90)]),
        ],
    ),
]
CHIFFRAGE_STORES = {
    "Leroy Merlin": ("1 rue Ernest Renan, 94200 Ivry-sur-Seine", "https://www.leroymerlin.fr"),
    "Point P": ("120 avenue Rouget de Lisle, 94400 Vitry-sur-Seine", "https://www.pointp.fr"),
    "Cedeo": ("6 rue des Mèches, 94000 Créteil", "https://www.cedeo.fr"),
    "Castorama": ("2 rue Kléber, 93100 Montreuil", "https://www.castorama.fr"),
    "Brico Dépôt": ("ZAC du Val Pompadour, 94460 Valenton", "https://www.bricodepot.fr"),
    "Tollens": ("30 rue de Montreuil, 94300 Vincennes", "https://www.tollens.com"),
    "Kiloutou": ("15 quai Marcel Boyer, 94200 Ivry-sur-Seine", "https://www.kiloutou.fr"),
}

# ---------------------------------------------------------------------------
# Planning tasks per site: (title, description, status, priority, labels, assignee persona, due in days from today)
# ---------------------------------------------------------------------------

TASKS = {
    "vitry": (
        "manager",
        [
            (
                "Đặt hàng BA13 + rail cho tầng 2",
                "120 tấm BA13, 60 rail, 140 montant — Point P giao trước thứ 2",
                "done",
                "high",
                ["Mua vật tư"],
                "manager",
                -20,
            ),
            (
                "Hẹn thợ điện kiểm tra tableau",
                "Anh Hải qua kiểm tra différentiel trước khi đóng trần",
                "done",
                "medium",
                ["Điện"],
                "manager",
                -12,
            ),
            (
                "Lát gạch phòng khách 60x60",
                "78 m², gạch Point P đã về kho Vitry",
                "in_progress",
                "high",
                ["Ốp lát"],
                "member",
                4,
            ),
            (
                "Ốp faïence phòng tắm tầng 1",
                "Chờ anh chị Garnier chọn màu joint",
                "blocked",
                "medium",
                ["Ốp lát", "Client"],
                "manager",
                6,
            ),
            ("Sơn lót tầng trệt", None, "todo", "medium", ["Sơn"], "member", 10),
            (
                "Đặt WC treo + bâti (Cedeo)",
                "2 bộ, xin giá lại vì Cedeo báo hết hàng",
                "todo",
                "high",
                ["Mua vật tư", "Nước"],
                "admin2",
                3,
            ),
            (
                "Chốt mẫu bếp với anh chị Garnier (avenant n°1)",
                "Client muốn xem mẫu ở Leroy Merlin thứ 7",
                "todo",
                "low",
                ["Client"],
                "owner",
                5,
            ),
            (
                "Gửi situation n°3 sau khi sơn xong",
                "Bản nháp đã có trong Factures",
                "backlog",
                "medium",
                ["Client", "Thanh toán"],
                "admin2",
                21,
            ),
            ("Dọn benne + đặt benne mới", None, "backlog", "low", [], None, None),
            (
                "Kiểm tra độ ẩm tường trước khi sơn",
                "Dùng máy đo độ ẩm trong kho",
                "backlog",
                "medium",
                ["Sơn"],
                "manager",
                14,
            ),
        ],
    ),
    "saintmaur": (
        "manager",
        [
            ("Đổ bê tông móng extension", "6 m³, thuê bơm bê tông", "done", "high", ["Gros œuvre"], "manager", -62),
            ("Đặt gỗ charpente + OSB (Gedimat)", None, "done", "medium", ["Mua vật tư"], "admin2", -38),
            (
                "Lợp ngói mái extension",
                "Còn mặt phía vườn, làm xong trước đợt mưa",
                "in_progress",
                "high",
                ["Mái"],
                "manager",
                3,
            ),
            (
                "Lắp baie coulissante 3 cánh",
                "Nhà cung cấp giao trễ, dự kiến tuần 51",
                "blocked",
                "medium",
                ["Menuiserie"],
                "manager",
                10,
            ),
            ("Đi ống nước + dây điện extension", None, "todo", "medium", ["Điện", "Nước"], "member", 7),
            (
                "Cách nhiệt tường extension 120 mm",
                "Laine de verre GR32, Point P",
                "todo",
                "medium",
                ["Cách nhiệt"],
                "member",
                14,
            ),
            ("Hẹn ông Chevalier xem mái", None, "todo", "low", ["Client"], "owner", 5),
            ("Nghiệm thu gros œuvre với bureau de contrôle", None, "backlog", "medium", ["Kiểm tra"], "owner", 20),
        ],
    ),
    "vincennes": (
        "manager_fr",
        [
            (
                "Commander faïence salle de bains",
                "26 m² blanc 30x60 + profilés alu",
                "done",
                "high",
                ["Achats"],
                "manager_fr",
                -15,
            ),
            (
                "Valider l'emplacement des prises avec les Delaunay",
                None,
                "done",
                "medium",
                ["Client", "Électricité"],
                "manager_fr",
                -8,
            ),
            ("Poser le tableau électrique", None, "in_progress", "high", ["Électricité"], "manager_fr", 2),
            (
                "Préparer la situation n°2",
                "Cloisons et électricité terminées : faire le métré",
                "todo",
                "urgent",
                ["Client", "Paiement"],
                "owner",
                1,
            ),
            (
                "Livraison cuisine (attente fournisseur)",
                "Livraison repoussée d'une semaine par le cuisiniste",
                "blocked",
                "medium",
                ["Achats"],
                "manager_fr",
                9,
            ),
            ("Peinture finition chambres", None, "todo", "medium", ["Peinture"], "manager_fr", 12),
            ("Réception des travaux", None, "backlog", "medium", ["Client"], "owner", 30),
        ],
    ),
    "montreuil": (
        "manager_fr",
        [
            ("Curage complet du local", None, "done", "high", ["Démolition"], "manager_fr", -55),
            (
                "Ouverture vitrine + pose IPN",
                "Bureau d'études : IPN 200, appuis validés",
                "done",
                "high",
                ["Gros œuvre"],
                "manager_fr",
                -35,
            ),
            (
                "Carrelage antidérapant du laboratoire",
                "R11 gris anthracite, joints époxy",
                "in_progress",
                "high",
                ["Carrelage"],
                "manager_fr",
                2,
            ),
            (
                "Relancer le client : situation n°1 impayée",
                "Échue depuis le 29/11",
                "todo",
                "urgent",
                ["Client", "Paiement"],
                "owner",
                1,
            ),
            (
                "Pose de la vitrine aluminium",
                "Le vitrier doit confirmer une nouvelle date",
                "blocked",
                "medium",
                ["Menuiserie"],
                "manager_fr",
                9,
            ),
            ("Raccordement four et chambre froide", None, "todo", "medium", ["Électricité"], "manager_fr", 6),
            ("Passage de la commission de sécurité ERP", None, "backlog", "medium", ["Client"], "owner", 35),
        ],
    ),
    "boulogne": (
        "owner",
        [
            ("Bảo vệ thang máy + hành lang chung", None, "done", "medium", ["Chuẩn bị"], "owner", -33),
            ("Dỡ bếp cũ + đục gạch tầng trệt", None, "done", "high", ["Phá dỡ"], "owner", -25),
            (
                "Đi lại đường điện tầng 1",
                "Theo plan điện mới chị Vasseur đã duyệt",
                "in_progress",
                "high",
                ["Điện"],
                None,
                5,
            ),
            ("Đặt WC treo + bâti (Cedeo)", "2 bộ cho 2 phòng tắm", "todo", "high", ["Mua vật tư", "Nước"], "admin2", 3),
            ("Gọi chị Vasseur chốt mẫu parquet", None, "todo", "low", ["Client"], "owner", 4),
            ("Đo lại cầu thang gỗ", "Thợ mộc qua đo thứ 5", "todo", "medium", ["Mộc"], None, 8),
            ("Ốp faïence 2 phòng tắm", "Chờ chốt mẫu", "backlog", "medium", ["Ốp lát"], None, 25),
        ],
    ),
}

# ---------------------------------------------------------------------------
# Notes (journal) per site: (category, title, description, done?).  Placeholders are filled from
# what the seed actually recorded: {acompte} {acompte_date} {paid} {paid_date} {paid_label}
# {overdue_number} {overdue_due}.
# ---------------------------------------------------------------------------

NOTES = {
    "vitry": (
        "manager",
        [
            (
                "inspection",
                "Kiểm tra điện trước khi đóng trần",
                "Anh Hải đã test différentiel 30 mA, OK. Chụp ảnh các hộp nối trước khi bắn placo.",
                True,
            ),
            (
                "delivery",
                "Point P giao 120 tấm BA13",
                "Giao lúc 7h30, thiếu 6 tấm hydro — Point P hứa giao bù thứ 5.",
                True,
            ),
            (
                "delivery",
                "Chờ Cedeo giao 2 bộ WC treo",
                "Cedeo báo hàng về thứ 5 tuần sau, nhớ có người ở chantier nhận.",
                False,
            ),
            (
                "payment",
                "Anh chị Garnier đã trả situation n°1",
                "Nhận {paid} € ngày {paid_date}, chuyển khoản vào tài khoản công ty.",
                True,
            ),
            (
                "decision",
                "Client chọn gạch 60x60 màu xám nhạt",
                "Gạch Point P, joint màu xám. Faïence phòng tắm giữ màu trắng.",
                False,
            ),
            (
                "call",
                "Gọi KTS về cầu thang lên tầng 2",
                "KTS gửi bản vẽ cầu thang mới trước thứ 6, client muốn bậc gỗ sồi.",
                False,
            ),
            ("general", "Chìa khóa chantier", "1 chìa để ở hộp khóa số (mã: hỏi anh Hùng), 1 chìa client giữ.", False),
            (
                "inspection",
                "Bureau de contrôle qua kiểm tra",
                "Hẹn ngày 15/12 lúc 9h, chuẩn bị hồ sơ điện + ảnh.",
                False,
            ),
        ],
    ),
    "saintmaur": (
        "manager",
        [
            ("inspection", "Bureau de contrôle kiểm tra cốt thép móng", "OK, đã chụp ảnh trước khi đổ bê tông.", True),
            ("delivery", "Gedimat giao gỗ charpente + OSB", "Giao thứ 5 lúc 8h, đủ hàng, để dưới bạt sau nhà.", True),
            ("payment", "Ông Chevalier đã trả situation n°1", "Nhận {paid} € ngày {paid_date} — {paid_label}.", True),
            ("decision", "Ngói mái extension", "Ông Chevalier chọn ngói màu nâu đỏ giống nhà chính.", True),
            (
                "call",
                "Hàng xóm bên trái gọi phàn nàn tiếng ồn",
                "Từ nay chạy máy cắt sau 8h, thứ 7 không làm ồn.",
                False,
            ),
            ("general", "Biển Déclaration préalable", "Biển DP treo ngoài cổng, giữ tới khi xong extension.", False),
        ],
    ),
    "ivry": (
        "manager",
        [
            (
                "payment",
                "Mme Lemaire chưa trả situation n°1",
                "Facture {overdue_number} quá hạn từ {overdue_due}. Anh Quân đã gọi, chị hẹn chuyển trước 15/12.",
                False,
            ),
            ("payment", "Acompte 30 % đã nhận", "Mme Lemaire chuyển {acompte} € ngày {acompte_date}.", True),
            ("call", "Gọi syndic xin lịch cắt nước chung", "Cắt nước tòa nhà thứ 3 từ 9h–12h để thay van tổng.", True),
            (
                "decision",
                "Client chọn gạch 60x60 màu xám nhạt",
                "Mẫu Brico Dépôt, joint xám. Faïence phòng tắm giữ màu trắng.",
                False,
            ),
            ("general", "Thang máy chung", "Bọc bảo vệ thang máy mỗi sáng, syndic nhắc 2 lần rồi.", False),
        ],
    ),
    "creteil": (
        "manager",
        [
            (
                "inspection",
                "Kiểm tra điện trước khi đóng trần",
                "Test différentiel OK, chụp ảnh hộp nối trước khi bắn placo.",
                True,
            ),
            ("delivery", "Point P giao BA13 + rail", "Giao đủ hàng, để trong phòng khách.", True),
            ("payment", "Ông Benali đã trả solde", "Nhận {paid} € ngày {paid_date}. Chantier đã thanh toán đủ.", True),
            (
                "general",
                "Bàn giao chìa khóa 06/11",
                "PV réception đã ký, không có réserve. Trả 2 chìa cho ông Benali.",
                True,
            ),
        ],
    ),
    "nanterre": (
        "owner",
        [
            (
                "inspection",
                "Réception với syndic",
                "Syndic và hội đồng chủ nhà kiểm tra mặt tiền, ký PV không réserve.",
                True,
            ),
            ("payment", "Syndic đã trả solde", "Nhận {paid} € ngày {paid_date}.", True),
            ("delivery", "Tháo giàn giáo", "Bên giàn giáo tới tháo ngày 16/10, vỉa hè đã dọn sạch.", True),
        ],
    ),
    "vincennes": (
        "manager_fr",
        [
            (
                "call",
                "Appel client : couleur peinture",
                "Mme Delaunay hésite entre blanc cassé et lin. Échantillons à poser vendredi.",
                False,
            ),
            ("delivery", "Livraison faïence", "Livrée le 4/11, 2 cartons cassés — avoir demandé au magasin.", True),
            ("decision", "Plan de travail en quartz validé", "Validé par Mme Delaunay, pose prévue semaine 51.", False),
            ("payment", "Acompte reçu", "Virement de {acompte} € reçu le {acompte_date}.", True),
            ("inspection", "Visite du syndic", "RAS sur les parties communes, penser à protéger l'ascenseur.", True),
            ("general", "Accès au chantier", "Badge parking à récupérer chez la gardienne, code porte 4721B.", False),
        ],
    ),
    "montreuil": (
        "manager_fr",
        [
            ("payment", "Acompte 30 % reçu", "Virement de {acompte} € reçu le {acompte_date}.", True),
            (
                "payment",
                "Situation n°1 impayée",
                "Facture {overdue_number} échue le {overdue_due}. Le gérant promet un virement d'ici le 15/12.",
                False,
            ),
            ("decision", "Carrelage du laboratoire", "R11 gris anthracite validé par le gérant, joints époxy.", True),
            ("call", "Appel du gérant", "Ouverture de la boulangerie prévue fin janvier : finir le labo avant.", False),
            ("general", "Horaires de chantier", "Pas de bruit avant 8h, les voisins du dessus ont un bébé.", False),
        ],
    ),
    "boulogne": (
        "owner",
        [
            ("general", "Chìa khóa + badge", "1 chìa + 1 badge ở hộp khóa số, mã hỏi anh Quân.", False),
            ("inspection", "Syndic kiểm tra bảo vệ thang máy", "OK, nhớ thay tấm bảo vệ mỗi tuần.", True),
            ("call", "Chị Vasseur muốn thêm tủ âm tường", "Phòng ngủ tầng trên, báo giá avenant trước 15/12.", False),
            (
                "decision",
                "Parquet chêne contrecollé",
                "Màu tự nhiên, ván 14 mm, chị Vasseur đã chọn ở showroom.",
                False,
            ),
            ("payment", "Acompte đã nhận", "Nhận {acompte} € ngày {acompte_date}.", True),
        ],
    ),
    "fontenay": (
        "owner",
        [
            ("decision", "Màu sơn", "Anh Masson chọn trắng ngà cho phòng khách, xanh sage phòng ngủ.", False),
            ("general", "Giờ làm việc", "Client ở trong nhà: làm từ 8h30 tới 17h, dọn sạch mỗi tối.", False),
        ],
    ),
    "paris11": (
        "owner",
        [
            ("payment", "Acompte 30 % reçu", "Virement de {acompte} € reçu le {acompte_date}.", True),
            ("inspection", "Visite du syndic", "RAS sur les parties communes, protéger l'escalier en bois.", True),
            ("decision", "Kitchenette", "Façades blanches mates et plan stratifié chêne validés par Mme Royer.", False),
        ],
    ),
    "levallois": (
        "owner",
        [
            ("payment", "Acompte 30 % reçu", "Virement de {acompte} € reçu le {acompte_date}.", True),
            (
                "call",
                "Appel de M. Dumas",
                "Il souhaite repeindre aussi le couloir : devis avenant en brouillon.",
                False,
            ),
        ],
    ),
}

# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------

COMPANY_CHAT = [
    ("owner", "Chào cả nhà, tuần này 7 chantier chạy song song, anh em chú ý an toàn nhé 👷", "vi"),
    ("admin2", "Nhắc anh em gửi ticket mua vật tư cho chị trước thứ 6 để chị nhập Chi phí.", "vi"),
    ("manager", "Ok chị. Vitry với Saint-Maur em gửi hết rồi.", "vi"),
    ("manager_fr", "Bonjour à tous, je suis à Vincennes toute la journée demain.", "fr"),
    ("owner", "Noël công ty nghỉ từ 24/12 tới hết 3/1, chantier nào cần làm thêm báo anh trước nhé.", "vi"),
    ("member", "Dạ anh.", "vi"),
    ("admin2", "Lương tháng 10 chị đã chuyển khoản hết, ai chưa nhận báo chị.", "vi"),
    ("manager", "Xe Trafic thứ 3 đi kiểm định, ai cần xe báo em trước.", "vi"),
    ("owner", "Pierre, mardi on fait le point sur Montreuil avec le client ?", "fr"),
    ("manager_fr", "Oui, mardi 10h sur place. J'en profite pour relancer la situation n°1, toujours pas payée.", "fr"),
    ("admin2", "Anh em nhớ cập nhật chấm công mỗi tối nhé, cuối tháng chị tính lương.", "vi"),
    ("manager", "Kho Vitry còn 2 máy khoan Hilti, ai mượn ghi vào app nhé.", "vi"),
    ("owner", "Tháng 11 chị Hà đang tính lương, thứ 6 này trả đợt 1.", "vi"),
    ("member", "Anh Hùng ơi mai em qua Saint-Maur hay ở Vitry ạ?", "vi"),
    ("manager", "Long ở Vitry nhé, lát gạch phòng khách cho xong.", "vi"),
    ("admin2", "Đã chuyển lương tháng 11 cho một số anh em, còn lại thứ 2 tuần sau.", "vi"),
]
PROJECT_CHATS = {
    "vitry": [
        ("manager", "Sáng nay Point P giao 120 tấm BA13, anh em ra phụ bốc hàng.", "vi"),
        ("member", "Em tới rồi anh, xe đang đậu trước cửa.", "vi"),
        ("owner", "Nhớ để placo trong garage, mai mưa.", "vi"),
        ("manager", "Phòng tắm tầng 1 đi ống xong, chiều thợ điện qua.", "vi"),
        ("admin2", "Ticket Leroy Merlin hôm qua 245 € ai mua vậy?", "vi"),
        ("member", "Em mua chị ạ, thẻ anh Hùng.", "vi"),
        ("manager", "Client muốn đổi vị trí ổ cắm phòng khách, anh Quân duyệt giúp em.", "vi"),
        ("owner", "Ok đổi được, tính thêm vào avenant.", "vi"),
        ("member", "Phòng khách lát được 40 m² rồi anh.", "vi"),
        ("manager", "Tốt lắm, mai làm tiếp hành lang.", "vi"),
        ("owner", "Thứ 2 client qua xem, dọn dẹp sạch sẽ giúp anh.", "vi"),
        ("member", "Dạ, chiều thứ 6 em dọn.", "vi"),
    ],
    "saintmaur": [
        ("manager", "Đổ bê tông móng extension xong, 6 m³.", "vi"),
        ("owner", "Nhớ tưới nước bê tông 3 ngày đầu.", "vi"),
        ("manager", "Gedimat giao gỗ charpente thứ 5.", "vi"),
        ("admin2", "Facture Gedimat em nhận rồi, 2 840 €.", "vi"),
        ("manager", "Mai trời mưa, anh em làm trong nhà.", "vi"),
        ("owner", "Mái che xong chưa em?", "vi"),
        ("manager", "Xong 70% anh, tuần sau lợp ngói.", "vi"),
    ],
    "vincennes": [
        ("manager_fr", "Le client passe jeudi 10h pour valider la faïence.", "fr"),
        ("owner", "Ok, em báo Pierre giữ mẫu màu trắng nhé.", "vi"),
        ("manager_fr", "Les plaques BA13 sont arrivées, on attaque les cloisons des chambres.", "fr"),
        ("admin2", "Pierre, peux-tu m'envoyer le ticket Tollens de lundi ?", "fr"),
        ("manager_fr", "C'est fait, je l'ai ajouté dans les dépenses avec la photo.", "fr"),
        ("owner", "Merci Pierre 👍", "fr"),
        ("manager_fr", "La cuisine est repoussée d'une semaine par le fournisseur.", "fr"),
    ],
    "montreuil": [
        ("manager_fr", "La vitrine arrive lundi matin, il faut 4 personnes pour la pose.", "fr"),
        ("owner", "Ok, anh cho Yannick, Kiều Hưng, Moussa và Đàm Tiến qua.", "vi"),
        ("manager_fr", "Carrelage du labo terminé, joints demain.", "fr"),
        ("admin2", "J'ai renvoyé la situation n°1 au gérant avec un rappel d'échéance.", "fr"),
        ("manager_fr", "Le client demande une prise supplémentaire derrière le comptoir.", "fr"),
    ],
}
REACTIONS = ["\U0001f44d", "❤️", "\U0001f64f", "\U0001f602", "\U0001f62e"]

# ---------------------------------------------------------------------------
# Library (bibliothèque) purchases per supplier and inventory
# ---------------------------------------------------------------------------

LIBRARY_IMPORTS = [
    {
        "supplier_name": "Leroy Merlin",
        "supplier_slug": "leroy-merlin",
        "supplier_website_url": "https://www.leroymerlin.fr",
        "records": [
            ("LM-69734512", "Plaque de plâtre BA13 250x120 cm", 9.90, "Matériaux de construction", "250 x 120 cm"),
            ("LM-70012455", "Rail R48 longueur 3 m", 4.20, "Matériaux de construction", "3 m"),
            ("LM-70012461", "Montant M48 longueur 3 m", 5.10, "Matériaux de construction", "3 m"),
            ("LM-82654410", "Enduit de lissage pâte 25 kg", 21.50, "Peinture", "25 kg"),
            ("LM-81120034", "Spot LED encastrable blanc 5 W", 8.90, "Luminaire", "Ø 85 mm"),
            ("LM-66543021", "Mitigeur lavabo chromé", 59.90, "Salle de bains", None),
            ("LM-71230987", "Silicone sanitaire blanc 300 ml", 7.90, "Droguerie", "300 ml"),
            ("LM-74120033", "Vis TTPC 25 mm boîte de 1000", 14.90, "Quincaillerie", "25 mm"),
        ],
    },
    {
        "supplier_name": "Point P",
        "supplier_slug": "point-p",
        "supplier_website_url": "https://www.pointp.fr",
        "records": [
            ("PP-100345", "Ciment CEM II 32,5 R sac 35 kg", 9.80, "Matériaux de construction", "35 kg"),
            ("PP-100512", "Parpaing creux 20x20x50", 1.65, "Matériaux de construction", "20x20x50"),
            ("PP-221040", "Plaque BA13 hydrofuge", 13.40, "Matériaux de construction", "250 x 120 cm"),
            ("PP-300777", "Treillis soudé ST25 2,40 x 6 m", 32.00, "Matériaux de construction", "2,40 x 6 m"),
        ],
    },
    {
        "supplier_name": "Cedeo",
        "supplier_slug": "cedeo",
        "supplier_website_url": "https://www.cedeo.fr",
        "records": [
            ("CD-5512340", "Tube PER nu Ø16 couronne 50 m", 39.00, "Plomberie", "Ø16 - 50 m"),
            ("CD-5519021", "WC suspendu avec bâti-support", 289.00, "Salle de bains", None),
            ("CD-5530988", "Mitigeur thermostatique douche", 149.00, "Salle de bains", None),
            ("CD-5541003", "Collecteur 4 départs", 54.00, "Plomberie", "4 départs"),
        ],
    },
]
WAREHOUSES_A = [
    ("Kho Vitry", "18 rue Gabriel Péri, 94400 Vitry-sur-Seine"),
    ("Garage Saint-Maur", "33 avenue Foch, 94100 Saint-Maur-des-Fossés"),
]
INVENTORY_A = [
    # (name, category, condition, qty, reference, where: warehouse index or site key, description)
    ("Perforateur SDS Hilti TE 30", "power_tool", "working", 2, "HIL-TE30-01", 0, None),
    ("Perforateur SDS Bosch GBH", "power_tool", "working", 3, "BOS-GBH-02", "vitry", None),
    ("Meuleuse 125 mm", "power_tool", "working", 4, None, "saintmaur", None),
    ("Meuleuse 230 mm", "power_tool", "damaged", 1, None, 0, "Disque bloqué, à réparer"),
    ("Visseuse à placo", "power_tool", "working", 3, None, "vincennes", None),
    ("Scie sur table", "machine", "working", 1, "SCI-01", 1, None),
    ("Bétonnière 160 L", "machine", "working", 1, None, "saintmaur", None),
    ("Aspirateur de chantier", "machine", "working", 2, None, "vitry", None),
    ("Niveau laser rotatif", "measuring", "working", 1, "LAS-ROT-01", 0, "Ne pas laisser sur chantier la nuit"),
    ("Laser croix", "measuring", "working", 2, None, "montreuil", None),
    ("Humidimètre", "measuring", "working", 1, None, 0, None),
    ("Échafaudage roulant 6 m", "access", "working", 1, None, "boulogne", None),
    ("Escabeau 6 marches", "access", "working", 5, None, 0, None),
    ("Tréteaux (paire)", "access", "damaged", 2, None, 1, "Un pied tordu"),
    ("Casques de chantier", "safety", "working", 12, None, 0, None),
    ("Harnais antichute", "safety", "working", 3, None, "saintmaur", None),
    ("Extincteur CO2", "safety", "working", 2, None, 0, None),
    ("Coupe-carrelage 90 cm", "hand_tool", "working", 2, None, "boulogne", None),
    ("Caisse à outils complète", "hand_tool", "working", 4, None, 1, None),
    ("Diable / chariot", "other", "working", 1, None, 0, None),
]
