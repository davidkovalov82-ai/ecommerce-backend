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
        "display_name": "Администратор Полки",
        "role": "admin",
    },
    {
        "key": "seller1",
        "email": "seller1@demo.example.com",
        "display_name": "Мастерская света и дома",
        "role": "customer",
        "avatar": "plant",
        "about": "Собираем тёплый свет, простую мебель и предметы для уютного дома. Отправляем в надёжной упаковке.",
    },
    {
        "key": "seller2",
        "email": "seller2@demo.example.com",
        "display_name": "Вещи на каждый день",
        "role": "customer",
        "avatar": "camera",
        "about": "Отбираем надёжную технику, посуду и вещи для прогулок и поездок. Всё проверено перед отправкой.",
    },
    {
        "key": "buyer1",
        "email": "buyer1@demo.example.com",
        "display_name": "Анна Покупатель",
        "role": "customer",
        "avatar": "camera",
    },
    {
        "key": "buyer2",
        "email": "buyer2@demo.example.com",
        "display_name": "Борис Покупатель",
        "role": "customer",
        "avatar": "mug",
    },
)

DEMO_CATEGORIES: tuple[str, ...] = (
    "Электроника",
    "Дом",
    "Кухня",
    "Одежда и обувь",
    "Спорт",
    "Книги",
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
    # Электроника (6) — seller1: 3, seller2: 3
    DemoProduct(
        seller_key="seller1",
        category="Электроника",
        title="Беспроводные наушники",
        description="Полноразмерные наушники закрытого типа с мягкими амбушюрами и ровным звучанием для дома и дороги.",
        price_minor=8900,
        stock=24,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b8/B%26W_P7_Wireless.jpg/960px-B%26W_P7_Wireless.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Электроника",
        title="Проигрыватель пластинок",
        description="Виниловый проигрыватель с ременным приводом, плавным микролифтом и классическим корпусом.",
        price_minor=15900,
        stock=5,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4f/Dual_CS_5000_Turntable_1987.jpg/960px-Dual_CS_5000_Turntable_1987.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Электроника",
        title="Полочная колонка",
        description="Компактная акустическая колонка с чистыми высокими частотами и плотным басом для комнаты.",
        price_minor=12900,
        stock=8,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/2/21/2016_Kolumna_g%C5%82o%C5%9Bnikowa_Altus_110.jpg/960px-2016_Kolumna_g%C5%82o%C5%9Bnikowa_Altus_110.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Электроника",
        title="Радиоприёмник с антенной",
        description="Портативный приёмник с выдвижной антенной и понятной настройкой волн для кухни, дачи и поездок.",
        price_minor=6900,
        stock=14,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a9/Vintage_Zenith_Transistor_Radio%2C_Model_RF42%2C_AM-FM_Bands%2C_AC_%26_Battery_Operation%2C_Telescopic_Antenna%2C_Made_In_Taiwan%2C_Circa_1974_%2849020569596%29.jpg/960px-Vintage_Zenith_Transistor_Radio%2C_Model_RF42%2C_AM-FM_Bands%2C_AC_%26_Battery_Operation%2C_Telescopic_Antenna%2C_Made_In_Taiwan%2C_Circa_1974_%2849020569596%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Электроника",
        title="Плёночный фотоаппарат",
        description="Классическая камера под плёнку 35 мм с надёжным корпусом и резким объективом для живых кадров.",
        price_minor=18900,
        stock=2,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/0/01/Yashica_MF-2_35mm_camera.jpg/960px-Yashica_MF-2_35mm_camera.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Электроника",
        title="Компактный аудиомикшер",
        description="Настольный микшерный пульт для домашней записи, подкастов и прямых эфиров.",
        price_minor=24900,
        stock=0,  # Намеренно без остатка для проверки состояния «Нет в наличии».
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/4/45/Mackie_1402-VLZ_Pro.jpg/960px-Mackie_1402-VLZ_Pro.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Дом (5) — seller1: 3, seller2: 2
    DemoProduct(
        seller_key="seller1",
        category="Дом",
        title="Настольная лампа с абажуром",
        description="Устойчивая рабочая лампа с мягким направленным светом для письменного стола и чтения вечером.",
        price_minor=4200,
        stock=18,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/c/cc/Anglepoise_1227.jpg/960px-Anglepoise_1227.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Дом",
        title="Стул с деревянными ножками",
        description="Мягкое сиденье и спинка, четыре ножки из бука. Подходит к обеденному и рабочему столу. Ножки прикручиваются ключом из комплекта.",
        price_minor=6400,
        stock=9,
        image_url="https://upload.wikimedia.org/wikipedia/commons/5/51/Wooden_Chair.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Дом",
        title="Фикус в горшке",
        description="Неприхотливый комнатный фикус с крупными листьями в простом горшке для спокойного зелёного акцента.",
        price_minor=2750,
        stock=4,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/0/02/Fiddle_Leaf_Fig_in_pot.jpg/960px-Fiddle_Leaf_Fig_in_pot.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Дом",
        title="Тёплая лампа Эдисона",
        description="Декоративная лампочка с открытой спиралью и мягким тёплым свечением для открытых светильников.",
        price_minor=1400,
        stock=60,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d3/Edison_incandescent_light_bulb_enclosed_in_cage.jpg/960px-Edison_incandescent_light_bulb_enclosed_in_cage.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Дом",
        title="Стеклянный подвесной светильник",
        description="Подвесной светильник с призматическим плафоном из толстого стекла для ровного общего света.",
        price_minor=15500,
        stock=9,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/6/64/Industrial_Holophane_pendant_light.jpg/960px-Industrial_Holophane_pendant_light.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Кухня (4) — seller1: 2, seller2: 2
    DemoProduct(
        seller_key="seller1",
        category="Кухня",
        title="Чайник для плиты, 2 литра",
        description="Удобный чайник с узким носиком для точного пролива воды при заваривании чая и кофе.",
        price_minor=3490,
        stock=12,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/1/17/Yellow_kettle_with_boiling_water_on_stovetop.jpeg/960px-Yellow_kettle_with_boiling_water_on_stovetop.jpeg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Кухня",
        title="Кружка «Сердце», 350 мл",
        description="Толстостенная керамическая кружка, которая долго сохраняет напиток тёплым и удобно ложится в руку.",
        price_minor=1190,
        stock=60,
        image_url="https://upload.wikimedia.org/wikipedia/commons/d/d1/1984_Mug-DoubleCasting_Masahiro-Mori.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Кухня",
        title="Ручная кофемолка с жерновами",
        description="Надёжная ручная мельница с регулировкой помола от эспрессо до френч-пресса.",
        price_minor=6800,
        stock=12,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/d/dc/00_2406_Handbetriebene_Kaffeem%C3%BChle.jpg/960px-00_2406_Handbetriebene_Kaffeem%C3%BChle.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Кухня",
        title="Стеклянный френч-пресс",
        description="Классический заварочный чайник из термостойкого стекла с мелким металлическим фильтром.",
        price_minor=3900,
        stock=21,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4b/Bodum_French_Press.jpg/960px-Bodum_French_Press.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Одежда и обувь (4) — seller1: 2, seller2: 2
    DemoProduct(
        seller_key="seller1",
        category="Одежда и обувь",
        title="Чемодан для ручной клади",
        description="Вместительный чемодан компактного размера для коротких поездок и выходных за городом.",
        price_minor=8500,
        stock=7,
        image_url="https://upload.wikimedia.org/wikipedia/commons/1/10/Suitcase.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled",
    ),
    DemoProduct(
        seller_key="seller1",
        category="Одежда и обувь",
        title="Городской рюкзак, 22 литра",
        description="Прочный рюкзак из плотного текстиля с просторным основным отделением для работы и учёбы.",
        price_minor=5600,
        stock=15,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/8/83/Quechua_backpack_-_A.jpg/960px-Quechua_backpack_-_A.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Одежда и обувь",
        title="Компактный складной зонт",
        description="Чёрный складной зонт с плотным куполом, который быстро сохнет и помещается в сумку.",
        price_minor=2800,
        stock=26,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d4/Closeup_of_black_umbrella_in_rain.jpg/960px-Closeup_of_black_umbrella_in_rain.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Одежда и обувь",
        title="Дорожная сумка выходного дня",
        description="Кожаная сумка с укреплёнными ручками, рассчитанная на одежду и вещи для пары дней в пути.",
        price_minor=16500,
        stock=10,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6a/Leather_duffel_bag_on_the_ground_%28Unsplash%29.jpg/960px-Leather_duffel_bag_on_the_ground_%28Unsplash%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Спорт (3) — seller1: 1, seller2: 2
    DemoProduct(
        seller_key="seller1",
        category="Спорт",
        title="Кроссовки для бега",
        description="Лёгкие кроссовки с амортизирующей подошвой и дышащим верхом для тренировок и прогулок.",
        price_minor=7450,
        stock=3,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a7/Running_shoes.jpg/960px-Running_shoes.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Спорт",
        title="Бутылка для воды, 700 мл",
        description="Многоразовая бутылка с герметичной крышкой для зала, прогулок и ежедневных поездок.",
        price_minor=1800,
        stock=40,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a9/Water_bottle_3.jpg/960px-Water_bottle_3.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Спорт",
        title="Разборная гантель, 10 кг",
        description="Удобный набор для домашних силовых упражнений с нескользящей рукоятью.",
        price_minor=3800,
        stock=20,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c1/A_pair_of_dumbbells.jpeg/960px-A_pair_of_dumbbells.jpeg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    # Книги (2) — seller1: 1, seller2: 1
    DemoProduct(
        seller_key="seller1",
        category="Книги",
        title="Набор из четырёх книг",
        description="Подборка из четырёх изданий в твёрдой обложке о повседневных вещах, архитектуре и уюте.",
        price_minor=4800,
        stock=11,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f2/Antique-books-woodward.jpg/960px-Antique-books-woodward.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
    ),
    DemoProduct(
        seller_key="seller2",
        category="Книги",
        title="Альбом по промышленному дизайну",
        description="Издание большого формата в плотной обложке с фотографиями классических предметов быта.",
        price_minor=3200,
        stock=16,
        image_url="https://thumb.wikimedia.org/wikipedia/commons/thumb/6/65/Hardcover_book_on_a_table_%28Unsplash%29.jpg/960px-Hardcover_book_on_a_table_%28Unsplash%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail",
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
    if me_status == 200 and isinstance(me_data, dict):
        patch_payload: dict[str, Any] = {}
        for field in ("display_name", "about", "avatar"):
            default_value = user.get(field)
            if default_value and not me_data.get(field):
                patch_payload[field] = default_value
        if patch_payload:
            patch_status, _ = http_fn(
                "PATCH",
                f"{base_url}/api/users/me",
                token=token,
                payload=patch_payload,
            )
            if patch_status != 200:
                raise SystemExit(
                    f"Failed to update profile for {email}: HTTP {patch_status}"
                )
    return token, created


def _list_seller_products(
    base_url: str,
    token: str,
    http_fn: Callable[..., tuple[int, Any]],
) -> dict[str, dict[str, Any]]:
    products: dict[str, dict[str, Any]] = {}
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
                products[item["title"].strip().casefold()] = item
        if len(items) < limit:
            break
        offset += limit
    return products


DEMO_FAVORITES: tuple[tuple[str, str], ...] = (
    ("buyer1", "Беспроводные наушники"),
    ("buyer1", "Проигрыватель пластинок"),
    ("buyer1", "Настольная лампа с абажуром"),
    ("buyer2", "Городской рюкзак, 22 литра"),
    ("buyer2", "Чайник для плиты, 2 литра"),
    ("buyer2", "Кроссовки для бега"),
)

DEMO_REVIEWS: tuple[tuple[str, str, int, str], ...] = (
    (
        "buyer1",
        "Беспроводные наушники",
        5,
        "Звук чистый и ровный, удобно сидят весь день 👍",
    ),
    (
        "buyer2",
        "Беспроводные наушники",
        4,
        "Хорошая модель за свои деньги, в дороге спасает от шума.",
    ),
    (
        "buyer1",
        "Проигрыватель пластинок",
        5,
        "Очень тёплое звучание и аккуратный корпус, довольна покупкой ✨",
    ),
    (
        "buyer2",
        "Настольная лампа с абажуром",
        5,
        "Светит мягко и уютно, на рабочем столе смотрится отлично.",
    ),
    (
        "buyer1",
        "Настольная лампа с абажуром",
        4,
        "Пришла целая, собирается за пару минут.",
    ),
    (
        "buyer2",
        "Стул с деревянными ножками",
        5,
        "Устойчивый и удобный, хорошо вписался в комнату.",
    ),
    (
        "buyer1",
        "Чайник для плиты, 2 литра",
        5,
        "Закипает быстро, ручка не греется 😊",
    ),
    (
        "buyer2",
        "Городской рюкзак, 22 литра",
        4,
        "Вместительный и лёгкий, ношу каждый день.",
    ),
)


def _seed_favorites_and_reviews(
    base_url: str,
    tokens: dict[str, str],
    product_ids_by_title: dict[str, int],
    http_fn: Callable[..., tuple[int, Any]],
) -> tuple[int, int]:
    favorites_created = 0
    existing_fav_ids: dict[str, set[int]] = {}
    for buyer_key in ("buyer1", "buyer2"):
        status, body = http_fn(
            "GET",
            f"{base_url}/api/users/me/favorites/ids",
            token=tokens[buyer_key],
        )
        if status == 200 and isinstance(body, dict) and isinstance(body.get("product_ids"), list):
            existing_fav_ids[buyer_key] = {
                pid for pid in body["product_ids"] if isinstance(pid, int)
            }
        else:
            existing_fav_ids[buyer_key] = set()

    for buyer_key, title in DEMO_FAVORITES:
        product_id = product_ids_by_title.get(title.strip().casefold())
        if product_id is None or product_id in existing_fav_ids[buyer_key]:
            continue
        status, _ = http_fn(
            "PUT",
            f"{base_url}/api/users/me/favorites/{product_id}",
            token=tokens[buyer_key],
        )
        if status != 200:
            raise SystemExit(
                f"Failed to seed favorite '{title}' for {buyer_key}: HTTP {status}"
            )
        existing_fav_ids[buyer_key].add(product_id)
        favorites_created += 1

    reviews_created = 0
    for buyer_key, title, rating, comment in DEMO_REVIEWS:
        product_id = product_ids_by_title.get(title.strip().casefold())
        if product_id is None:
            continue
        me_status, me_body = http_fn(
            "GET",
            f"{base_url}/api/products/{product_id}/reviews/me",
            token=tokens[buyer_key],
        )
        if (
            me_status == 200
            and isinstance(me_body, dict)
            and me_body.get("review") is not None
        ):
            # Отзыв уже есть — не дублируем и не затираем ручные правки.
            continue
        status, _ = http_fn(
            "POST",
            f"{base_url}/api/products/{product_id}/reviews",
            token=tokens[buyer_key],
            payload={"rating": rating, "comment": comment},
        )
        if status == 409:
            continue
        if status != 201:
            raise SystemExit(
                f"Failed to seed review for '{title}' by {buyer_key}: HTTP {status}"
            )
        reviews_created += 1

    return favorites_created, reviews_created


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

    # Seed products idempotently per seller; update image_url only for existing non-archived demo products.
    seller_existing: dict[str, dict[str, dict[str, Any]]] = {}
    for seller_key in ("seller1", "seller2"):
        seller_existing[seller_key] = _list_seller_products(
            base_url, tokens[seller_key], http_fn
        )

    products_created = 0
    products_updated = 0
    for product in DEMO_PRODUCTS:
        title_key = product.title.strip().casefold()
        existing = seller_existing[product.seller_key].get(title_key)
        if existing is not None:
            if (
                not existing.get("is_archived", False)
                and isinstance(existing.get("id"), int)
                and existing.get("image_url") != product.image_url
            ):
                patch_status, updated_prod = http_fn(
                    "PATCH",
                    f"{base_url}/api/products/{existing['id']}",
                    token=tokens[product.seller_key],
                    payload={"image_url": product.image_url},
                )
                if patch_status != 200:
                    raise SystemExit(
                        f"Failed to update image_url for '{product.title}': HTTP {patch_status}"
                    )
                if isinstance(updated_prod, dict):
                    seller_existing[product.seller_key][title_key] = updated_prod
                else:
                    existing["image_url"] = product.image_url
                products_updated += 1
            continue
        category_id = category_ids[product.category.strip().casefold()]
        status, created_prod = http_fn(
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
        seller_existing[product.seller_key][title_key] = (
            created_prod
            if isinstance(created_prod, dict)
            else {"title": product.title, "image_url": product.image_url}
        )
        products_created += 1

    product_ids_by_title: dict[str, int] = {}
    for seller_map in seller_existing.values():
        for title_key, prod in seller_map.items():
            if (
                not prod.get("is_archived", False)
                and isinstance(prod.get("id"), int)
            ):
                product_ids_by_title[title_key] = prod["id"]

    favorites_created, reviews_created = _seed_favorites_and_reviews(
        base_url, tokens, product_ids_by_title, http_fn
    )

    return {
        "users_created": users_created,
        "categories_created": categories_created,
        "products_created": products_created,
        "products_updated": products_updated,
        "favorites_created": favorites_created,
        "reviews_created": reviews_created,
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
        f"products_updated={summary['products_updated']} "
        f"favorites_created={summary['favorites_created']} "
        f"reviews_created={summary['reviews_created']} "
        f"(demo_categories={summary['total_categories']}, demo_products={summary['total_products']})"
    )


if __name__ == "__main__":
    main()
