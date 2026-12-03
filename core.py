#!/usr/bin/env python3

"""
core.py — Cérebro do app "Versículos da Manhã".

Toda a lógica fica aqui e é usada por:
  - app.py            (interface Streamlit, 1 clique ou modo manual)
  - versiculo_do_dia.py (modo automático sem interface, para agendamento)

Pipeline completo (gerar_post_do_dia):
  1. Lê o banco de versículos (geral, salmos ou data religiosa)
  2. Escolhe um versículo INÉDITO (consultando o Google Sheets de usados)
  3. Quebra o texto em linhas equilibradas
  4. Gera a paisagem de fundo via API de imagem (com variação dinâmica)
  5. Calcula a cor da caixa automaticamente a partir da imagem
  6. Compõe o PNG final (caixa semitransparente + texto + referência)
  7. Registra o versículo como usado no Google Sheets
"""

import os
import re
import io
import json
import base64
import random
from pathlib import Path
from datetime import datetime, date
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

# ---------------------------------------------------------------------------
# Caminhos
# ---------------------------------------------------------------------------
APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
OUTPUT_DIR = APP_DIR / "outputs"
VERSES_MD = DATA_DIR / "versiculos_pouco_conhecidos.md"
SALMOS_MD = DATA_DIR / "salmos.md"
DATAS_MD  = DATA_DIR / "datas_religiosas.md"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Google Sheets — cliente singleton
# ---------------------------------------------------------------------------
_gs_client = None

def _get_sheet(aba: str = "geral"):
    """Retorna a worksheet do Google Sheets. Autentica na primeira chamada."""
    global _gs_client
    import gspread
    from google.oauth2.service_account import Credentials

    if _gs_client is None:
        creds_json = os.environ.get("GOOGLE_CREDENTIALS")
        if not creds_json:
            raise RuntimeError(
                "GOOGLE_CREDENTIALS não definida. Configure o secret no Hugging Face."
            )
        creds_dict = json.loads(creds_json)
        scopes = [
            "https://spreadsheets.google.com/feeds",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
        _gs_client = gspread.authorize(creds)

    sheet_id = os.environ.get("GOOGLE_SHEETS_ID")
    if not sheet_id:
        raise RuntimeError(
            "GOOGLE_SHEETS_ID não definida. Configure o secret no Hugging Face."
        )
    spreadsheet = _gs_client.open_by_key(sheet_id)
    return spreadsheet.worksheet(aba)

# ---------------------------------------------------------------------------
# Prompts de paisagem — catálogo amplo + variação dinâmica para evitar
# que o modelo retorne a mesma imagem para o mesmo tema.
# ---------------------------------------------------------------------------

# Modificadores aleatórios aplicados em TODA chamada para forçar variedade.
_TIMES_OF_DAY = [
    "early dawn with soft pastel colors",
    "golden hour at sunrise with warm amber light",
    "mid-morning with bright clear light",
    "late afternoon with long golden shadows",
    "magic hour just before sunset with deep orange tones",
    "dusk with violet and pink sky",
    "blue hour just after sunset",
    "starlit clear night with moonlight",
]

_WEATHER = [
    "perfectly clear sky with a few wispy cirrus clouds",
    "soft cumulus clouds scattered across a vast sky",
    "light morning mist drifting through the scene",
    "gentle haze giving the air a luminous quality",
    "dramatic clouds parting to let beams of light through",
    "dewy fresh air after a light rain, with rainbow hints",
    "subtle fog rolling in the distance",
    "crisp dry atmosphere with crystal-clear visibility",
]

_CAMERA = [
    "wide-angle composition with deep depth of field",
    "eye-level perspective emphasizing scale and depth",
    "low-angle shot looking slightly upward",
    "elevated aerial-like viewpoint",
    "leading lines guiding the eye into the distance",
    "rule-of-thirds composition with strong foreground interest",
    "panoramic feel within square framing",
    "tight composition focusing on textures and details",
]

_PALETTE = [
    "warm palette dominated by amber, gold and soft red",
    "cool palette of teal, emerald and deep blue",
    "earthy palette of ochre, sienna and forest green",
    "pastel palette of peach, lavender and mint",
    "high-contrast palette with rich saturated colors",
    "muted, painterly palette evoking calm",
    "vibrant tropical palette with lush greens and turquoise",
    "soft monochrome-leaning palette with subtle accents",
]

_SEASONS = ["spring", "summer", "autumn", "winter"]

_LANDSCAPE_BASE = "{quality_prefix} of {scene_desc} in square format (1:1). {time}, {weather}. {camera}. {palette}. {extra} {quality_suffix}"

_QUALITY_PREFIX = "A breathtaking, ultra-realistic photograph"
_QUALITY_SUFFIX = (
    "Professional nature photography, cinematic natural light, high resolution, "
    "photorealistic, fine textural detail, sharp focus, no text, no logos, "
    "no people, no buildings, no artificial elements."
)

# Cada paisagem agora é um conjunto de variações de cena, sorteadas a cada chamada.
LANDSCAPES = {
    "Floresta / Amazônia": [
        "a luminous Amazon rainforest river winding through dense canopy",
        "the heart of an Amazon rainforest with massive buttress-rooted trees and hanging vines",
        "a hidden waterfall deep in the Amazon jungle with mossy boulders",
        "an Amazon stream cutting through fern-filled understory with shafts of light",
        "the upper canopy of the Amazon seen from above, with mist rising between treetops",
    ],
    "Oceano / fiorde": [
        "a Norwegian fjord with emerald water surrounded by steep cliffs",
        "an Icelandic fjord with black sand shores and turquoise water",
        "a deep glacial fjord with snowy peaks reflected in mirror-like water",
        "a winding fjord lined with pine forests and isolated rocky islets",
    ],
    "Deserto / amanhecer": [
        "vast golden Saharan dunes rolling toward the horizon",
        "rippled desert dunes with a lone wind-sculpted ridge in the foreground",
        "red sand dunes of Namibia with delicate shadow patterns",
        "a Wadi Rum desert valley with towering sandstone formations",
        "Arabian desert dunes meeting a distant oasis of palm trees",
    ],
    "Montanhas nevadas": [
        "snow-capped Nordic mountains around a still crystal lake",
        "the Patagonian Andes with jagged peaks and a glacial lake",
        "the Swiss Alps in winter with pristine snowfields and pine forests",
        "Himalayan peaks rising above a sea of clouds",
        "a remote Rocky Mountain valley with frozen river and snow-laden firs",
    ],
    "Falésias costeiras": [
        "dramatic Irish coastal cliffs with waves crashing below",
        "Mediterranean limestone cliffs plunging into deep blue water",
        "Portuguese Algarve cliffs with golden rock arches and turquoise sea",
        "Faroese sea cliffs covered in green grass meeting the North Atlantic",
        "Australian Great-Ocean-Road style cliffs with sea stacks at low tide",
    ],
    "Leito de rio cristalino": [
        "a shallow crystal-clear riverbed flowing over smooth pebbles",
        "a transparent mountain stream with trout-visible water and mossy stones",
        "a slow river bend in a forest with sunlit underwater pebbles",
        "a karst spring pool with impossibly clear water and limestone bed",
    ],
    "Cataratas tropicais": [
        "a multi-tiered tropical waterfall surrounded by lush jungle",
        "a powerful jungle waterfall with rainbow mist at its base",
        "a hidden cascading waterfall feeding a turquoise plunge pool",
        "a wide jungle waterfall with vines and tropical flowers along its edges",
    ],
    "Savana africana": [
        "a vast African savanna with a lone acacia tree silhouetted",
        "rolling Serengeti grasslands stretching to a distant horizon",
        "a Kenyan savanna at golden hour with scattered acacias and termite mounds",
        "Maasai Mara plains with a winding river and dramatic sky",
    ],
    "Aurora boreal": [
        "vivid green and violet aurora borealis dancing above snowy peaks",
        "northern lights reflected on a frozen Icelandic lake",
        "aurora swirls over a Finnish forest of snow-covered pines",
        "aurora ribbons over Lofoten islands with sea and mountains",
    ],
    "Campos de lavanda": [
        "endless rows of purple lavender fields in Provence",
        "lavender fields with a stone farmhouse and cypress trees in the distance",
        "rolling hills of lavender meeting wheat fields under a wide sky",
        "a lavender path leading toward distant mountains",
    ],
    "Vulcões e lava": [
        "an Icelandic volcano with steam rising from black lava fields",
        "Hawaiian volcanic landscape with glowing lava flows and dark basalt",
        "a dormant volcanic crater with a turquoise lake inside",
        "lava fields covered in green moss with distant volcanic peaks",
    ],
    "Lagos alpinos": [
        "a turquoise alpine lake surrounded by jagged peaks and pine forest",
        "a glacial lake with floating ice fragments and snowy mountains",
        "a calm mountain lake at dawn with perfect reflection of peaks",
        "a high-altitude tarn ringed by wildflower meadows",
    ],
    "Florestas de bambu": [
        "a serene bamboo forest with dappled light filtering through tall stems",
        "a stone path winding through a dense bamboo grove",
        "morning mist drifting through a bamboo forest in Japan",
        "a quiet bamboo grove with a small wooden bridge over a stream",
    ],
    "Pradarias floridas": [
        "a wide alpine meadow bursting with wildflowers under a vast sky",
        "rolling prairies covered in golden grasses and patches of blue lupine",
        "a Texas-style wildflower field of bluebonnets and indian paintbrush",
        "a Tuscan meadow of poppies and daisies with distant cypress trees",
    ],
    "Praias paradisíacas": [
        "a Maldivian beach with white sand and crystal-clear turquoise lagoon",
        "a Caribbean beach with palm trees leaning over the water",
        "a deserted tropical beach with sandbars stretching into the sea",
        "a Polynesian atoll with shallow turquoise water and coral patches",
    ],
    "Vales e cânions": [
        "the Grand-Canyon-like layered red rock walls catching golden light",
        "a deep slot canyon with sculpted sandstone curves and a beam of light",
        "a vast green valley between massive cliffs with a winding river",
        "Icelandic canyon Fjaðrárgljúfur with mossy walls and a small stream",
    ],
    "Plantações em terraços": [
        "Balinese rice terraces glowing emerald green in soft light",
        "Filipino mountainside rice terraces with reflective water pools",
        "Chinese tea terraces curving along forested hills",
        "Peruvian Inca terraces with mountains in the background",
    ],
    "Bosques outonais": [
        "a New England forest in peak autumn with red and gold canopy",
        "a Japanese momiji forest with maples in fiery red",
        "an Eastern European beech forest with golden leaves carpeting the ground",
        "an autumn lake surrounded by birch and maple trees in full color",
    ],
    "Geleiras e icebergs": [
        "a vast blue glacier flowing between mountains into a calm bay",
        "an Antarctic seascape with massive icebergs and reflective water",
        "a Greenland fjord filled with floating turquoise icebergs",
        "an Alaskan tidewater glacier with crisp blue ice cliffs",
    ],
    "Pântanos e mangues": [
        "a tranquil mangrove forest at high tide with tangled prop roots",
        "a misty wetland with cypress trees and Spanish moss",
        "a Pantanal-style wetland with reeds and reflective channels",
        "a calm bayou with still water and overhanging branches",
    ],
    "Estepes e tundras": [
        "the wide Mongolian steppe rolling under an immense sky",
        "a Patagonian tundra with wind-shaped grasses and distant peaks",
        "an Icelandic highland with moss-covered lava plains",
        "a Tibetan plateau with shimmering high-altitude lakes",
    ],
    "Recifes vistos de cima": [
        "a coral atoll seen from above with turquoise lagoon and white sand",
        "an aerial view of a Pacific reef with patterns of coral and deep channels",
        "a horseshoe-shaped reef with a sandy spit and a shipwreck silhouette",
        "shallow tropical waters with visible coral gardens and sandbars",
    ],
    "Estrada cênica": [
        "a winding mountain road through autumn forest at sunrise",
        "a desert highway cutting through red rock canyons",
        "a coastal cliff road with the ocean on one side and cliffs on the other",
        "an empty road through a high alpine pass with snowy peaks ahead",
    ],
    "Caverna de cristal": [
        "an ice cave with translucent blue walls and natural light entering",
        "a crystal-lined geode-like cavern with light reflecting on quartz",
        "a sea cave with sunlight piercing the water and casting blue ripples",
        "a lava tube with smooth dark walls and a distant skylight opening",
    ],
    "Céu estrelado": [
        "a vast Milky Way arching over a quiet mountain lake",
        "a starry sky over endless desert dunes",
        "a starlit sky over a snowy pine forest",
        "a starry night above a calm ocean horizon",
    ],
    "Ilhas tropicais vistas do alto": [
        "an aerial view of a lush volcanic island ringed by turquoise reef",
        "a scattering of tiny palm-covered islets in a calm turquoise sea",
        "a tropical archipelago with emerald hills and white sand coves",
        "an overhead view of a jungle-covered island with a hidden lagoon",
    ],
    "Jardins de flores de cerejeira": [
        "a Japanese garden in full cherry blossom bloom with a stone lantern",
        "a row of blossoming sakura trees along a quiet canal",
        "a hillside orchard of cherry blossoms with petals drifting in the breeze",
        "an ancient temple courtyard framed by pink cherry blossom canopies",
    ],
    "Florestas de sequoias": [
        "towering redwood trees with sunbeams piercing the misty canopy",
        "a fern-covered forest floor beneath ancient giant sequoias",
        "a quiet trail winding between colossal redwood trunks",
        "morning fog drifting through a grove of coastal redwoods",
    ],
    "Campos de girassóis": [
        "an endless field of sunflowers facing the morning sun",
        "rolling hills of sunflowers under a wide golden sky",
        "a sunflower field with a rustic wooden fence and distant hills",
        "sunflowers stretching to the horizon beneath scattered clouds",
    ],
    "Lagoas termais": [
        "a steaming geothermal hot spring surrounded by snow",
        "a turquoise thermal lagoon with mineral-rich milky water",
        "a mountain hot spring pool with rising mist at dawn",
        "terraced mineral hot springs cascading down a hillside",
    ],
    "Penhascos e faróis": [
        "a lone lighthouse atop a windswept coastal cliff",
        "a white lighthouse overlooking crashing waves at sunset",
        "a rocky headland lighthouse surrounded by sea foam",
        "a remote island lighthouse under a dramatic sky",
    ],
    "Vinhedos ao entardecer": [
        "rolling Tuscan vineyard hills bathed in golden evening light",
        "terraced vineyards overlooking a valley with a distant villa",
        "rows of grapevines stretching toward misty hills at dusk",
        "a countryside vineyard with cypress trees lining the horizon",
    ],
    "Dunas costeiras": [
        "windswept coastal sand dunes covered in sparse dune grass",
        "rolling beach dunes with the ocean visible beyond the ridge",
        "sculpted coastal dunes catching long shadows at sunrise",
        "a boardwalk path winding through grassy seaside dunes",
    ],
    "Florestas nevadas": [
        "a silent pine forest blanketed in fresh snow",
        "snow-laden fir trees under a soft winter sky",
        "a frozen forest path with icicles hanging from branches",
        "a snowy woodland clearing with deer tracks in the foreground",
    ],
    "Paisagens rurais e campos verdes": [
        "rolling green English countryside with hedgerows and grazing sheep",
        "a patchwork of green farm fields under a wide open sky",
        "a quiet pastoral valley with a winding stream and stone fences",
        "gentle rolling hills of an Irish countryside in soft morning light",
    ],
    "Baías e enseadas serenas": [
        "a calm turquoise bay encircled by forested hills",
        "a quiet fishing cove with still water and moored wooden boats",
        "a sheltered coastal inlet with clear shallow water over sand",
        "a peaceful bay at sunrise with mist rising off the water",
    ],
}

def _stylize_scene_desc(scene_desc: str, season_hint: str | None = None) -> str:
    """Adiciona um leve toque sazonal ou ambiental aleatório à descrição."""
    if season_hint is None:
        season_hint = random.choice(_SEASONS)
    season_phrase = {
        "spring": "with subtle spring freshness",
        "summer": "with the vibrancy of full summer",
        "autumn": "with autumnal warmth in the surrounding vegetation",
        "winter": "with crisp wintery atmosphere",
    }[season_hint]
    return f"{scene_desc} {season_phrase}"


def _seed_token() -> str:
    """Pequeno token aleatório anexado ao prompt para evitar cache do modelo."""
    return f"variation seed: {random.randint(100000, 999999)}"


def escolher_prompt(landscape: str | None = None) -> tuple[str, str]:
    """Retorna (nome_da_paisagem, prompt). Aleatório se landscape=None.

    Cada chamada produz um prompt único combinando:
      - cena específica dentro do tema (sorteada)
      - horário do dia, clima, ângulo de câmera, paleta (sorteados)
      - leve toque sazonal e seed numérico para evitar repetição.
    """
    if not landscape or landscape not in LANDSCAPES:
        landscape = random.choice(list(LANDSCAPES.keys()))

    scenes = LANDSCAPES[landscape]
    scene = random.choice(scenes) if isinstance(scenes, list) else str(scenes)
    scene_desc = _stylize_scene_desc(scene)

    time = random.choice(_TIMES_OF_DAY)
    weather = random.choice(_WEATHER)
    camera = random.choice(_CAMERA)
    palette = random.choice(_PALETTE)
    extra = _seed_token()

    prompt = _LANDSCAPE_BASE.format(
        quality_prefix=_QUALITY_PREFIX,
        scene_desc=scene_desc,
        time=time,
        weather=weather,
        camera=camera,
        palette=palette,
        extra=extra,
        quality_suffix=_QUALITY_SUFFIX,
    )
    return landscape, prompt

# ---------------------------------------------------------------------------
# Banco de versículos
# ---------------------------------------------------------------------------
def parse_verses(md_path: Path = VERSES_MD) -> list[dict]:
    text = md_path.read_text(encoding="utf-8")
    verses = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|") or line.startswith("|---") or "Referência" in line:
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) >= 2 and parts[0] and parts[1]:
            verses.append({"referencia": parts[0], "texto": parts[1]})
    return verses

def parse_salmos() -> list[dict]:
    if not SALMOS_MD.exists():
        return []
    return parse_verses(SALMOS_MD)

def parse_datas_religiosas() -> dict[str, list[dict]]:
    if not DATAS_MD.exists():
        return {}
    text = DATAS_MD.read_text(encoding="utf-8")
    datas = {}
    current_section = None
    for line in text.splitlines():
        line_stripped = line.strip()
        if line_stripped.startswith("## "):
            current_section = line_stripped[3:].strip()
            datas[current_section] = []
        elif current_section and line_stripped.startswith("|") and not line_stripped.startswith("|---") and "Referência" not in line_stripped:
            parts = [p.strip() for p in line_stripped.strip("|").split("|")]
            if len(parts) >= 2 and parts[0] and parts[1]:
                datas[current_section].append({"referencia": parts[0], "texto": parts[1]})
    return datas

# ---------------------------------------------------------------------------
# Detecção automática de data religiosa
# ---------------------------------------------------------------------------
def _calcular_pascoa(ano: int) -> date:
    a = ano % 19
    b, c = divmod(ano, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    return date(ano, mes, dia + 1)

def detectar_data_religiosa(hoje: date | None = None) -> str | None:
    if hoje is None:
        hoje = date.today()
    ano = hoje.year
    datas_fixas = {
        (12, 25): "Natal (25 de dezembro)",
        (8, 15): "Assunção de Nossa Senhora (15 de agosto)",
        (12, 8): "Imaculada Conceição (8 de dezembro)",
        (11, 1): "Todos os Santos (1 de novembro)",
        (10, 12): "Dia de Nossa Senhora Aparecida (12 de outubro)",
        (1, 6): "Epifania / Dia de Reis (6 de janeiro)",
        (3, 25): "Anunciação do Senhor (25 de março)",
    }
    if (hoje.month, hoje.day) in datas_fixas:
        return datas_fixas[(hoje.month, hoje.day)]
    from datetime import timedelta
    pascoa = _calcular_pascoa(ano)
    datas_moveis = {
        pascoa: "Páscoa (data móvel)",
        pascoa - timedelta(days=46): "Quaresma / Quarta-feira de Cinzas (data móvel)",
        pascoa - timedelta(days=2): "Sexta-feira Santa (data móvel)",
        pascoa + timedelta(days=49): "Pentecostes (data móvel)",
        pascoa + timedelta(days=60): "Corpus Christi (data móvel)",
        pascoa + timedelta(days=39): "Ascensão do Senhor (data móvel)",
    }
    return datas_moveis.get(hoje)

def obter_versiculos_data_religiosa(nome_data: str) -> list[dict]:
    return parse_datas_religiosas().get(nome_data, [])

def listar_datas_religiosas() -> list[str]:
    return list(parse_datas_religiosas().keys())

# ---------------------------------------------------------------------------
# Controle de usados — Google Sheets
# ---------------------------------------------------------------------------
def read_used(banco: str = "geral") -> set[str]:
    """Lê os versículos já usados do Google Sheets."""
    try:
        ws = _get_sheet(banco)
        valores = ws.col_values(1)  # coluna A
        return {v.strip() for v in valores if v.strip()}
    except Exception as e:
        # Fallback silencioso: retorna conjunto vazio se Sheets não estiver disponível
        print(f"[AVISO] Não foi possível ler usados do Sheets ({banco}): {e}")
        return set()

def read_used_salmos() -> set[str]:
    return read_used("salmos")

def mark_used(reference: str, banco: str = "geral") -> None:
    """Registra um versículo como usado no Google Sheets."""
    try:
        ws = _get_sheet(banco)
        usados = read_used(banco)
        if reference not in usados:
            ws.append_row([reference])
    except Exception as e:
        print(f"[AVISO] Não foi possível registrar usados no Sheets ({banco}): {e}")

def unmark_used(reference: str, banco: str = "geral") -> bool:
    """Remove um versículo da lista de usados (apaga a linha no Google Sheets).

    Retorna True se a referência foi encontrada e removida, False caso contrário.
    Apaga TODAS as ocorrências da referência (caso haja duplicatas).
    """
    try:
        ws = _get_sheet(banco)
        valores = ws.col_values(1)  # coluna A
        # Coleta os índices (1-based) das linhas que casam com a referência.
        # Removemos de baixo para cima para não bagunçar a indexação.
        indices = [i + 1 for i, v in enumerate(valores) if v.strip() == reference.strip()]
        if not indices:
            return False
        for idx in reversed(indices):
            ws.delete_rows(idx)
        return True
    except Exception as e:
        print(f"[AVISO] Não foi possível desmarcar versículo no Sheets ({banco}): {e}")
        return False

def escolher_versiculo_inedito(verses: list[dict] | None = None,
                               banco: str = "geral") -> dict:
    """Sorteia um versículo que ainda não está no banco de usados."""
    verses = verses if verses is not None else parse_verses()
    usados = read_used(banco)
    ineditos = [v for v in verses if v["referencia"] not in usados]
    if not ineditos:
        if banco == "salmos":
            raise RuntimeError(
                "Não há Salmos inéditos no banco. Adicione novos em "
                f"{SALMOS_MD} ou limpe a aba 'salmos' no Google Sheets."
            )
        raise RuntimeError(
            "Não há versículos inéditos no banco. Adicione novos versículos em "
            f"{VERSES_MD} ou limpe a aba 'geral' no Google Sheets."
        )
    return random.choice(ineditos)

# ---------------------------------------------------------------------------
# Quebra de linha equilibrada
# ---------------------------------------------------------------------------
def quebrar_linhas(text: str, max_chars: int = 34) -> str:
    text = " ".join(text.split())
    if len(text) <= max_chars:
        return text
    words = text.split()
    import math
    n_lines = max(2, math.ceil(len(text) / max_chars))
    target = len(text) / n_lines
    lines, current = [], ""
    for word in words:
        test = (current + " " + word).strip()
        if current and len(test) > target and (len(lines) < n_lines - 1):
            lines.append(current)
            current = word
        else:
            current = test
    if current:
        lines.append(current)
    return "\n".join(lines)

def safe_filename(ref: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", ref).strip("_")


def carregar_foto_galeria(fonte, tamanho: tuple[int, int] = (1024, 1024)) -> Image.Image:
    """Carrega uma foto enviada, corrige a orientação e prepara um fundo quadrado.

    ``fonte`` pode ser um caminho ou um objeto binário, como o ``UploadedFile``
    do Streamlit. O recorte é central e a saída usa o mesmo tamanho das paisagens
    geradas pela API, mantendo a proporção visual da tipografia e da caixa.
    """
    try:
        if hasattr(fonte, "seek"):
            fonte.seek(0)
        with Image.open(fonte) as original:
            img = ImageOps.exif_transpose(original)
            img.load()
            img = img.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, TypeError) as exc:
        raise ValueError(
            "Não foi possível abrir a foto. Escolha um arquivo JPG, PNG ou WEBP válido."
        ) from exc

    if img.width < 320 or img.height < 320:
        raise ValueError(
            "A foto é pequena demais. Escolha uma imagem com pelo menos 320 × 320 pixels."
        )

    return ImageOps.fit(
        img,
        tamanho,
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )


# ---------------------------------------------------------------------------
# Geração da paisagem via API de imagem
# ---------------------------------------------------------------------------
def gerar_paisagem(prompt: str, size: str = "1024x1024", timeout: int = 120) -> Image.Image:
    if not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError(
            "OPENAI_API_KEY não definida. Configure a chave de API "
            "(variável de ambiente) antes de gerar imagens."
        )
    try:
        from openai import OpenAI
    except ImportError as e:
        raise RuntimeError(
            "Pacote 'openai' não instalado. Rode: pip install -r requirements.txt"
        ) from e
    client = OpenAI()
    model = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-1")
    resp = client.images.generate(model=model, prompt=prompt, size=size, n=1)
    data = resp.data[0]
    b64 = getattr(data, "b64_json", None)
    if b64:
        return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    url = getattr(data, "url", None)
    if url:
        import urllib.request
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return Image.open(io.BytesIO(r.read())).convert("RGB")
    raise RuntimeError("A API não retornou imagem (sem b64_json nem url).")

# ---------------------------------------------------------------------------
# Cor automática da caixa a partir da imagem
# ---------------------------------------------------------------------------
def cor_caixa_automatica(img: Image.Image, alpha: int = 155) -> tuple[int, int, int, int]:
    pequena = img.convert("RGB").resize((1, 1))
    r, g, b = pequena.getpixel((0, 0))
    fator = 0.32
    return (int(r * fator), int(g * fator), int(b * fator), alpha)

# ---------------------------------------------------------------------------
# Composição da imagem final
# ---------------------------------------------------------------------------
def _find_font(bold: bool = True) -> str | None:
    env = os.environ.get("FONTE_BOLD" if bold else "FONTE_REG")
    if env and os.path.exists(env):
        return env
    bold_cands = [
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
        "/Library/Fonts/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf",
        "C:\\Windows\\Fonts\\georgiab.ttf",
        "C:\\Windows\\Fonts\\timesbd.ttf",
    ]
    reg_cands = [
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
        "/Library/Fonts/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
        "C:\\Windows\\Fonts\\georgia.ttf",
        "C:\\Windows\\Fonts\\times.ttf",
    ]
    for p in (bold_cands if bold else reg_cands):
        if os.path.exists(p):
            return p
    return None

def _wrap_lines(draw, text_lines, font, max_width):
    wrapped = []
    for line in text_lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        if bbox[2] - bbox[0] <= max_width:
            wrapped.append(line)
            continue
        current = ""
        for word in line.split():
            test = current + (" " if current else "") + word
            if draw.textbbox((0, 0), test, font=font)[2] > max_width:
                if current:
                    wrapped.append(current)
                current = word
            else:
                current = test
        if current:
            wrapped.append(current)
    return wrapped

def compor_imagem(img_fundo, versiculo, referencia, saida,
                  cor_caixa=(15, 50, 35, 155), fonte_v_size=108,
                  fonte_r_size=72, stroke_width=5):
    img = img_fundo if isinstance(img_fundo, Image.Image) else Image.open(img_fundo)
    img = ImageOps.exif_transpose(img).convert("RGBA")
    W, H = img.size
    if W != H:
        side = min(W, H)
        img = img.crop(((W - side) // 2, (H - side) // 2,
                        (W - side) // 2 + side, (H - side) // 2 + side))
        W, H = img.size
    fb, fr = _find_font(True), _find_font(False)
    if not fb or not fr:
        raise RuntimeError(
            "Nenhuma fonte serifada encontrada. Instale uma fonte serifada "
            "ou defina FONTE_BOLD e FONTE_REG apontando para arquivos .ttf."
        )
    bmx, bmy = int(W * 0.05), int(H * 0.15)
    bx0, by0, bx1, by1 = bmx, bmy, W - bmx, H - bmy
    pad = 50
    tx0, ty0, tx1, ty1 = bx0 + pad, by0 + pad, bx1 - pad, by1 - pad
    ta_w, box_inner_h = tx1 - tx0, ty1 - ty0
    gap = 50
    tmp = ImageDraw.Draw(Image.new("RGB", (W, H)))
    ajustou = False
    while fonte_v_size >= 36:
        fv = ImageFont.truetype(fb, fonte_v_size)
        frt = ImageFont.truetype(fr, fonte_r_size)
        wrapped = _wrap_lines(tmp, versiculo.split("\n"), fv, ta_w)
        line_h = int(fonte_v_size * 1.4)
        rb = tmp.textbbox((0, 0), referencia, font=frt)
        total = len(wrapped) * line_h + gap + (rb[3] - rb[1])
        if total <= box_inner_h:
            break
        fonte_v_size -= 4
        fonte_r_size = max(32, fonte_r_size - 3)
        ajustou = True
    fv = ImageFont.truetype(fb, fonte_v_size)
    frt = ImageFont.truetype(fr, fonte_r_size)
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(
        [bx0, by0, bx1, by1], radius=40, fill=tuple(cor_caixa))
    img = Image.alpha_composite(img, overlay).convert("RGB")
    draw = ImageDraw.Draw(img)
    wrapped = _wrap_lines(draw, versiculo.split("\n"), fv, ta_w)
    line_h = int(fonte_v_size * 1.4)
    total_v = len(wrapped) * line_h
    rb = draw.textbbox((0, 0), referencia, font=frt)
    rw, rh = rb[2] - rb[0], rb[3] - rb[1]
    start_y = ty0 + (box_inner_h - (total_v + gap + rh)) // 2
    stroke_color = (10, 35, 20)
    for i, line in enumerate(wrapped):
        bb = draw.textbbox((0, 0), line, font=fv)
        x = tx0 + (ta_w - (bb[2] - bb[0])) // 2
        draw.text((x, start_y + i * line_h), line, font=fv, fill=(255, 255, 255),
                  stroke_width=stroke_width, stroke_fill=stroke_color)
    draw.text((tx1 - rw, start_y + total_v + gap), referencia, font=frt,
              fill=(255, 255, 230), stroke_width=max(1, stroke_width - 2),
              stroke_fill=stroke_color)
    img.save(saida, quality=95)
    return {"saida": str(saida), "ajuste_fonte": ajustou,
            "fonte_v": fonte_v_size, "fonte_r": fonte_r_size,
            "tamanho": img.size}

# ---------------------------------------------------------------------------
# PIPELINE COMPLETO
# ---------------------------------------------------------------------------
def gerar_post_do_dia(landscape: str | None = None, registrar: bool = True,
                       forcar_referencia: str | None = None,
                       banco: str = "geral") -> dict:
    if banco == "salmos":
        verses = parse_salmos()
    elif banco == "geral":
        verses = parse_verses()
    else:
        verses = obter_versiculos_data_religiosa(banco)
        if not verses:
            raise RuntimeError(f"Nenhum versículo encontrado para '{banco}'.")

    if forcar_referencia:
        match = [v for v in verses if v["referencia"] == forcar_referencia]
        if not match:
            raise RuntimeError(f"Referência '{forcar_referencia}' não está no banco.")
        verso = match[0]
    else:
        if banco in ("salmos", "geral"):
            verso = escolher_versiculo_inedito(verses, banco=banco)
        else:
            verso = random.choice(verses)

    texto_quebrado = quebrar_linhas(verso["texto"])
    nome_paisagem, prompt = escolher_prompt(landscape)
    bg = gerar_paisagem(prompt)
    cor = cor_caixa_automatica(bg)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = OUTPUT_DIR / f"versiculo_{safe_filename(verso['referencia'])}_{ts}.png"
    info = compor_imagem(bg, texto_quebrado, verso["referencia"], str(out),
                          cor_caixa=cor)

    if registrar and banco in ("salmos", "geral"):
        mark_used(verso["referencia"], banco=banco)

    return {
        "referencia": verso["referencia"],
        "texto": verso["texto"],
        "paisagem": nome_paisagem,
        "cor_caixa": cor,
        "registrado": registrar,
        "banco": banco,
        **info,
    }
