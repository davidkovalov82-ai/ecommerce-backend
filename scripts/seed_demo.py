"""Idempotent demo data seeder via public API (localhost only, explicit opt-in)."""

from __future__ import annotations

import json
import os
import secrets
import shlex
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
REPO_ROOT = Path(__file__).resolve().parent.parent

DEMO_USERS: tuple[dict[str, str], ...] = (
    {
        "key": "admin",
        "email": "admin@demo.example.com",
        "display_name": "Demo Admin",
        "role": "admin",
    },
    {
        "key": "seller1",
        "email": "seller1@demo.example.com",
        "display_name": "Nordic Craft Studio",
        "role": "customer",
    },
    {
        "key": "seller2",
        "email": "seller2@demo.example.com",
        "display_name": "Everyday Goods Co.",
        "role": "customer",
    },
    {
        "key": "buyer1",
        "email": "buyer1@demo.example.com",
        "display_name": "Alice Buyer",
        "role": "customer",
    },
    {
        "key": "buyer2",
        "email": "buyer2@demo.example.com",
        "display_name": "Bob Buyer",
        "role": "customer",
    },
)

DEMO_CATEGORIES: tuple[str, ...] = (
    "Audio & Headphones",
    "Desk & Workspace",
    "Coffee & Kitchen",
    "Bags & Travel",
    "Home Lighting",
)


@dataclass(frozen=True)
class DemoProduct:
    seller_key: str
    category: str
    title: str
    description: str
    price_minor: int
    stock: int
    image_url: str


DEMO_PRODUCTS: tuple[DemoProduct, ...] = (
    # Audio & Headphones (5) — seller1: 3, seller2: 2
    DemoProduct(
        seller_key="seller1",
        category="Audio & Headphones",
        title="Studio Over-Ear Headphones",
        description="Closed-back studio headphones with balanced sound and padded ear cups for long listening sessions.",
        price_minor=14900,
        stock=14,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/8/8b/Headphones.jpg/960px-Headphones.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Audio & Headphones",
        title="Wireless Earbuds Case",
        description="Compact true-wireless earbuds with a pocket charging case for daily commuting.",
        price_minor=7900,
        stock=22,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/9/90/ActiveSound_wireless_earbuds_by_Hykker_%28POJM200483%29.jpg/960px-ActiveSound_wireless_earbuds_by_Hykker_%28POJM200483%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Audio & Headphones",
        title="USB Condenser Microphone",
        description="Large-diaphragm condenser microphone suited for podcasts, voice-overs, and clear video calls.",
        price_minor=18900,
        stock=9,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/0/0a/AKG_C214_Condenser_microphone.jpg/960px-AKG_C214_Condenser_microphone.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Audio & Headphones",
        title="Portable Bluetooth Speaker",
        description="Rugged cylindrical Bluetooth speaker delivering crisp room-filling audio on the move.",
        price_minor=9500,
        stock=18,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/6/67/JBL_Flip_3_bluetooth_speaker_%28DSCF2653%29.jpg/960px-JBL_Flip_3_bluetooth_speaker_%28DSCF2653%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Audio & Headphones",
        title="Compact Audio Mixer",
        description="Multi-channel desktop audio mixer for home recording and live streaming setups.",
        price_minor=24900,
        stock=0,  # Intentionally out of stock for storefront empty-stock verification.
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a0/TASCAM%2C_ExpoMusic_2010.jpg/960px-TASCAM%2C_ExpoMusic_2010.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Desk & Workspace (5) — seller1: 3, seller2: 2
    DemoProduct(
        seller_key="seller1",
        category="Desk & Workspace",
        title="Mechanical Keyboard",
        description="Tactile mechanical keyboard with durable keycaps designed for comfortable all-day typing.",
        price_minor=12900,
        stock=16,
        image_url="https://upload.wikimedia.org/wikipedia/commons/d/df/Mechanical_keyboard_example.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Desk & Workspace",
        title="Ultrawide Computer Monitor",
        description="Expansive desktop display with clean minimalist framing for focused multitasking.",
        price_minor=39900,
        stock=7,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/5/5a/Apple_computer_monitors_desk_%28Unsplash%29.jpg/960px-Apple_computer_monitors_desk_%28Unsplash%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Desk & Workspace",
        title="Wireless Ergonomic Mouse",
        description="Cordless sculpted mouse with smooth optical tracking and quiet click response.",
        price_minor=4500,
        stock=30,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d7/Wireless_mouse.jpg/960px-Wireless_mouse.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Desk & Workspace",
        title="Adjustable Laptop Stand",
        description="Elevated laptop stand that improves posture and airflow across compact desks.",
        price_minor=5400,
        stock=25,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/4/43/Laptop_stand.jpg/960px-Laptop_stand.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Desk & Workspace",
        title="HD USB Webcam",
        description="Plug-and-play USB webcam with crisp lens optics for remote meetings and streaming.",
        price_minor=6200,
        stock=19,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/6/63/USB_webcam_for_PC.jpg/960px-USB_webcam_for_PC.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Coffee & Kitchen (5) — seller1: 2, seller2: 3
    DemoProduct(
        seller_key="seller1",
        category="Coffee & Kitchen",
        title="Ceramic Pour-Over Dripper",
        description="Ribbed pour-over coffee dripper that ensures steady extraction for clean morning brews.",
        price_minor=2900,
        stock=35,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/d/df/Manual_drip_%28pour-over%29_coffee.jpg/960px-Manual_drip_%28pour-over%29_coffee.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Coffee & Kitchen",
        title="Manual Burr Coffee Grinder",
        description="Durable hand-crank burr grinder with adjustable settings from espresso to French press.",
        price_minor=6800,
        stock=12,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/1/19/Coffee_burr_grinder.jpg/960px-Coffee_burr_grinder.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Coffee & Kitchen",
        title="Gooseneck Pouring Kettle",
        description="Precision spout coffee kettle tailored for slow, controlled manual pour-over brewing.",
        price_minor=5800,
        stock=15,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c2/Coffee_Pour_Over_Setup.jpg/960px-Coffee_Pour_Over_Setup.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Coffee & Kitchen",
        title="Ceramic Espresso Cup",
        description="Thick-walled espresso cup designed to retain warmth and highlight rich crema.",
        price_minor=1600,
        stock=48,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/f/fd/Espresso_cup.jpg/960px-Espresso_cup.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Coffee & Kitchen",
        title="Glass French Press",
        description="Classic borosilicate glass press coffee maker with fine stainless-steel mesh filter.",
        price_minor=3900,
        stock=21,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4b/Bodum_French_Press.jpg/960px-Bodum_French_Press.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Bags & Travel (5) — seller1: 2, seller2: 3
    DemoProduct(
        seller_key="seller1",
        category="Bags & Travel",
        title="Canvas Everyday Backpack",
        description="Sturdy utility backpack with roomy main compartment for work, study, or weekend trips.",
        price_minor=8900,
        stock=17,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f8/Backpack_%28AM_650840%29.jpg/960px-Backpack_%28AM_650840%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Bags & Travel",
        title="Weekender Duffle Bag",
        description="Leather carry-on duffle bag with reinforced handles for short overnight getaways.",
        price_minor=16500,
        stock=10,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6a/Leather_duffel_bag_on_the_ground_%28Unsplash%29.jpg/960px-Leather_duffel_bag_on_the_ground_%28Unsplash%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Bags & Travel",
        title="Insulated Steel Water Bottle",
        description="Leak-resistant reusable water bottle ideal for commuting, gym sessions, and hikes.",
        price_minor=2400,
        stock=40,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a9/Water_bottle_3.jpg/960px-Water_bottle_3.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Bags & Travel",
        title="Compact Folding Umbrella",
        description="Wind-resistant black pocket umbrella with quick-drying canopy for unpredictable weather.",
        price_minor=2800,
        stock=26,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d4/Closeup_of_black_umbrella_in_rain.jpg/960px-Closeup_of_black_umbrella_in_rain.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Bags & Travel",
        title="Urban Messenger Bag",
        description="Weather-resistant crossbody messenger bag built for cycling and everyday city carry.",
        price_minor=11500,
        stock=13,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ec/FreitagBag.jpg/960px-FreitagBag.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Home Lighting (4) — seller1: 2, seller2: 2
    DemoProduct(
        seller_key="seller1",
        category="Home Lighting",
        title="Minimalist Desk Lamp",
        description="Articulated task lamp inspired by classic studio geometry for focused desk illumination.",
        price_minor=13900,
        stock=11,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/c/cc/Anglepoise_1227.jpg/960px-Anglepoise_1227.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Home Lighting",
        title="Warm Edison Light Bulb",
        description="Vintage filament light bulb emitting a soft warm glow for exposed-bulb fixtures.",
        price_minor=1400,
        stock=60,
        image_url="https://upload.wikimedia.org/wikipedia/commons/7/76/Edison_bulb.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Home Lighting",
        title="Wooden Table Lamp",
        description="Layered ambient table lamp designed to soften glare in living rooms and bedrooms.",
        price_minor=17900,
        stock=8,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ed/PH_Table_Lamp.jpg/960px-PH_Table_Lamp.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Home Lighting",
        title="Glass Pendant Lamp",
        description="Prismatic glass hanging pendant fixture delivering bright diffused overhead light.",
        price_minor=15500,
        stock=9,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/6/64/Industrial_Holophane_pendant_light.jpg/960px-Industrial_Holophane_pendant_light.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
)


def validate_seed_environment(env: dict[str, str] | os._Environ[str]) -> str:
    """Validate explicit opt-in and localhost-only target URL."""
    if env.get("ALLOW_DEMO_SEED", "").strip().lower() != "true":
        raise SystemExit(
            "Refusing to run demo seed: set ALLOW_DEMO_SEED=true explicitly."
        )

    base_url = env.get("DEMO_BASE_URL", "http://localhost:8000").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base_url)
    try:
        _ = parsed.port
    except ValueError as exc:
        raise SystemExit(f"Invalid DEMO_BASE_URL port: {base_url}") from exc
    if parsed.scheme not in ("http", "https"):
        raise SystemExit(f"DEMO_BASE_URL must use http or https: {base_url}")
    if (
        parsed.username is not None
        or parsed.password is not None
        or "@" in parsed.netloc
    ):
        raise SystemExit("DEMO_BASE_URL must not contain embedded credentials.")
    if parsed.hostname not in ALLOWED_HOSTS:
        raise SystemExit(
            f"Refusing to seed non-localhost host '{parsed.hostname}'. "
            "Allowed hosts: localhost, 127.0.0.1, ::1."
        )
    return base_url


def _generate_password() -> str:
    # Guaranteed >= 28 chars with upper, lower, digit, and punctuation.
    return f"{secrets.token_urlsafe(18)}!A1a"


def _write_json_0600(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".demo-creds-",
        dir=str(path.parent),
    )
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp_name, path)
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def load_or_create_credentials(path: Path) -> dict[str, str]:
    """Load existing demo credentials or generate random ones with mode 0600."""
    creds: dict[str, str] = {}
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise SystemExit(f"Invalid credentials file format: {path}")
        for key, value in raw.items():
            if isinstance(key, str) and isinstance(value, str) and value:
                creds[key] = value

    changed = False
    for user in DEMO_USERS:
        email = user["email"]
        if email not in creds:
            creds[email] = _generate_password()
            changed = True

    if changed or not path.exists():
        _write_json_0600(path, creds)
    else:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return creds


def parse_retry_after(header_value: str | None, default: float = 2.0) -> float:
    if not header_value:
        return default
    raw = header_value.strip()
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(0.0, value)


def request_json(
    method: str,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    token: str | None = None,
    timeout: float = 15.0,
    max_retries: int = 20,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[int, Any]:
    """Perform an HTTP JSON request, retrying 429 responses using Retry-After."""
    headers: dict[str, str] = {"Accept": "application/json"}
    body: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < max_retries:
                delay = parse_retry_after(exc.headers.get("Retry-After")) + 0.25
                sleep_fn(delay)
                continue
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed_err = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed_err = raw
            return exc.code, parsed_err
    raise RuntimeError(f"Exceeded retry limit for {method} {url}")


def bootstrap_admin(
    *,
    email: str,
    password: str,
    display_name: str,
    env: dict[str, str] | os._Environ[str],
) -> None:
    """Create or verify the admin account via ensure_admin.py with password on stdin."""
    custom_cmd = env.get("DEMO_ADMIN_CMD", "").strip()
    if custom_cmd:
        cmd = [
            *shlex.split(custom_cmd),
            "--email",
            email,
            "--display-name",
            display_name,
            "--password-stdin",
        ]
    else:
        project = env.get("COMPOSE_PROJECT_NAME", "").strip() or "commerce"
        compose_files = shlex.split(env.get("DEMO_COMPOSE_FILES", "-f compose.yaml"))
        cmd = ["docker", "compose", "-p", project]
        env_file = env.get("DEMO_COMPOSE_ENV_FILE", "").strip()
        if env_file:
            cmd.extend(["--env-file", env_file])
        cmd.extend(compose_files)
        cmd.extend(
            [
                "exec",
                "-T",
                "users",
                "python",
                "scripts/ensure_admin.py",
                "--email",
                email,
                "--display-name",
                display_name,
                "--password-stdin",
            ]
        )

    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        input=f"{password}\n",
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise SystemExit(
            f"Admin bootstrap failed (exit {proc.returncode}) for {email}: {err}"
        )


def _login(
    base_url: str,
    email: str,
    password: str,
    http_fn: Callable[..., tuple[int, Any]],
) -> tuple[int, str | None]:
    status, data = http_fn(
        "POST",
        f"{base_url}/api/auth/login",
        payload={"email": email, "password": password},
    )
    if (
        status == 200
        and isinstance(data, dict)
        and isinstance(data.get("access_token"), str)
    ):
        return status, data["access_token"]
    return status, None


def _ensure_user_and_token(
    base_url: str,
    user: dict[str, str],
    password: str,
    http_fn: Callable[..., tuple[int, Any]],
) -> tuple[str, bool]:
    email = user["email"]
    status, token = _login(base_url, email, password, http_fn)
    created = False
    if status == 401 and user["role"] != "admin":
        reg_status, _ = http_fn(
            "POST",
            f"{base_url}/api/users",
            payload={"email": email, "password": password},
        )
        if reg_status not in (201, 409):
            raise SystemExit(f"Failed to register {email}: HTTP {reg_status}")
        created = reg_status == 201
        status, token = _login(base_url, email, password, http_fn)
    if status != 200 or not token:
        raise SystemExit(f"Failed to log in as {email}: HTTP {status}")

    me_status, me_data = http_fn("GET", f"{base_url}/api/users/me", token=token)
    if (
        me_status == 200
        and isinstance(me_data, dict)
        and not me_data.get("display_name")
    ):
        patch_status, _ = http_fn(
            "PATCH",
            f"{base_url}/api/users/me",
            token=token,
            payload={"display_name": user["display_name"]},
        )
        if patch_status != 200:
            raise SystemExit(
                f"Failed to set display_name for {email}: HTTP {patch_status}"
            )
    return token, created


def _list_seller_product_titles(
    base_url: str,
    token: str,
    http_fn: Callable[..., tuple[int, Any]],
) -> set[str]:
    titles: set[str] = set()
    limit = 100
    offset = 0
    while True:
        status, data = http_fn(
            "GET",
            f"{base_url}/api/users/me/products?archived=all&limit={limit}&offset={offset}",
            token=token,
        )
        if status != 200 or not isinstance(data, dict):
            raise SystemExit(f"Failed to list seller products: HTTP {status}")
        items = data.get("items", [])
        if not isinstance(items, list):
            raise SystemExit("Unexpected seller products response shape")
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("title"), str):
                titles.add(item["title"].strip().casefold())
        if len(items) < limit:
            break
        offset += limit
    return titles


def run_seed(
    *,
    env: dict[str, str] | os._Environ[str] | None = None,
    http_fn: Callable[..., tuple[int, Any]] = request_json,
    admin_bootstrap_fn: Callable[..., None] = bootstrap_admin,
) -> dict[str, int]:
    active_env = env if env is not None else os.environ
    base_url = validate_seed_environment(active_env)
    raw_creds_path = Path(active_env.get("DEMO_CREDENTIALS_FILE", ".demo-credentials"))
    creds_path = (
        raw_creds_path if raw_creds_path.is_absolute() else REPO_ROOT / raw_creds_path
    )
    creds = load_or_create_credentials(creds_path)

    admin_spec = next(u for u in DEMO_USERS if u["role"] == "admin")
    admin_bootstrap_fn(
        email=admin_spec["email"],
        password=creds[admin_spec["email"]],
        display_name=admin_spec["display_name"],
        env=active_env,
    )

    tokens: dict[str, str] = {}
    users_created = 0
    for user in DEMO_USERS:
        token, created = _ensure_user_and_token(
            base_url, user, creds[user["email"]], http_fn
        )
        tokens[user["key"]] = token
        if created:
            users_created += 1

    # Seed categories idempotently (admin).
    cat_status, existing_cats = http_fn("GET", f"{base_url}/api/categories")
    if cat_status != 200 or not isinstance(existing_cats, list):
        raise SystemExit(f"Failed to list categories: HTTP {cat_status}")
    category_ids: dict[str, int] = {}
    for cat in existing_cats:
        if (
            isinstance(cat, dict)
            and isinstance(cat.get("name"), str)
            and isinstance(cat.get("id"), int)
        ):
            category_ids[cat["name"].strip().casefold()] = cat["id"]

    categories_created = 0
    for cat_name in DEMO_CATEGORIES:
        key = cat_name.strip().casefold()
        if key in category_ids:
            continue
        status, created_cat = http_fn(
            "POST",
            f"{base_url}/api/categories",
            token=tokens["admin"],
            payload={"name": cat_name},
        )
        if (
            status == 201
            and isinstance(created_cat, dict)
            and isinstance(created_cat.get("id"), int)
        ):
            category_ids[key] = created_cat["id"]
            categories_created += 1
        elif status == 409:
            # Created concurrently or differs in casing; refresh listing.
            ref_status, ref_cats = http_fn("GET", f"{base_url}/api/categories")
            if ref_status == 200 and isinstance(ref_cats, list):
                for cat in ref_cats:
                    if (
                        isinstance(cat, dict)
                        and isinstance(cat.get("name"), str)
                        and isinstance(cat.get("id"), int)
                    ):
                        category_ids[cat["name"].strip().casefold()] = cat["id"]
            if key not in category_ids:
                raise SystemExit(
                    f"Category conflict for '{cat_name}' but not found in listing"
                )
        else:
            raise SystemExit(f"Failed to create category '{cat_name}': HTTP {status}")

    # Seed products idempotently per seller (never modify existing or foreign data).
    seller_existing: dict[str, set[str]] = {}
    for seller_key in ("seller1", "seller2"):
        seller_existing[seller_key] = _list_seller_product_titles(
            base_url, tokens[seller_key], http_fn
        )

    products_created = 0
    for product in DEMO_PRODUCTS:
        title_key = product.title.strip().casefold()
        if title_key in seller_existing[product.seller_key]:
            continue
        category_id = category_ids[product.category.strip().casefold()]
        status, _ = http_fn(
            "POST",
            f"{base_url}/api/products",
            token=tokens[product.seller_key],
            payload={
                "title": product.title,
                "description": product.description,
                "image_url": product.image_url,
                "price_minor": product.price_minor,
                "currency": "EUR",
                "stock": product.stock,
                "active": True,
                "category_id": category_id,
            },
        )
        if status != 201:
            raise SystemExit(
                f"Failed to create product '{product.title}': HTTP {status}"
            )
        seller_existing[product.seller_key].add(title_key)
        products_created += 1

    return {
        "users_created": users_created,
        "categories_created": categories_created,
        "products_created": products_created,
        "total_categories": len(DEMO_CATEGORIES),
        "total_products": len(DEMO_PRODUCTS),
    }


def main() -> None:
    summary = run_seed()
    print(
        "Demo seed complete: "
        f"users_created={summary['users_created']} "
        f"categories_created={summary['categories_created']} "
        f"products_created={summary['products_created']} "
        f"(demo_categories={summary['total_categories']}, demo_products={summary['total_products']})"
    )


if __name__ == "__main__":
    main()
