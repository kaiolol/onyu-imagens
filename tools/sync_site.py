#!/usr/bin/env python3
"""Copia o catálogo e os textos do painel para o HTML do site.

Uso:
  sync_site.py --data DIR --hash-only
  sync_site.py --data DIR --html ARQUIVO [--html OUTRO] --img PASTA_IMG [--pages RAIZ_DO_SITE]

DIR é a pasta salva pelo ArtifactData (action list, out_dir), com as pastas
produtos/, fotos/ e conteudo/. Os blocos entre os marcadores /*@@PRODUTOS@@*/ e
/*@@CONTEUDO@@*/ do HTML são substituídos. Nada mais no arquivo é alterado.
"""
import argparse, base64, hashlib, html as _html, json, os, re, shutil, subprocess, sys, tempfile
from string import Template
from urllib.parse import quote

DESTINOS = {"produtos", "kits", "rotina", "pele", "faq", "sobre"}
LINKS = {"envio", "troca", "privacidade"}
MAX = {"curto": 160, "texto": 1200}
AVISO_PADRAO = "Pedidos pelo WhatsApp · Frete e pagamento combinados na conversa"
BASE = "https://kbeautyonyu.com.br"
LOJA = {"nome": "K-beauty", "whatsapp": "5564992267477", "telefone": "(64) 99226-7477", "instagram": "onyu.kbeauty"}
VERSAO_PAGINAS = "paginas-v1"   # mude ao alterar o modelo das páginas: força nova geração na próxima sincronização


def carregar(pasta):
    saida = {}
    if not os.path.isdir(pasta):
        return saida
    for nome in sorted(os.listdir(pasta)):
        if not nome.endswith(".json"):
            continue
        with open(os.path.join(pasta, nome), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("data"), dict):
            d = d["data"]
        saida[nome[:-5]] = d
    return saida


def txt(v, limite=MAX["texto"]):
    return v.strip()[:limite] if isinstance(v, str) else ""


def js(obj):
    s = json.dumps(obj, ensure_ascii=False)
    return s.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def jpeg(url):
    if not isinstance(url, str) or not url.startswith("data:image/jpeg;base64,"):
        return None
    try:
        b = base64.b64decode(url.split(",", 1)[1], validate=True)
    except Exception:
        return None
    return b if b[:3] == b"\xff\xd8\xff" and len(b) < 2_000_000 else None


def montar(dados_dir):
    if not os.path.isdir(os.path.join(dados_dir, "produtos")):
        raise SystemExit(f"pasta {dados_dir}/produtos não encontrada: os dados do painel não foram baixados; nada foi alterado")
    prods = carregar(os.path.join(dados_dir, "produtos"))
    fotos = carregar(os.path.join(dados_dir, "fotos"))
    cont = carregar(os.path.join(dados_dir, "conteudo")).get("principal")
    h = hashlib.sha256()
    h.update(VERSAO_PAGINAS.encode())
    itens, imagens = [], {}
    visiveis = [(k, p) for k, p in prods.items() if p.get("ativo") is not False]
    visiveis.sort(key=lambda kp: (kp[1].get("ordem") or 0, kp[0]))
    for pid, p in visiveis:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid):
            continue
        it = {"id": pid, "marca": txt(p.get("marca"), 80), "cat": txt(p.get("cat"), 40) or "Outros", "nome": txt(p.get("nome"), 140)}
        if txt(p.get("tam"), 40):
            it["tam"] = txt(p.get("tam"), 40)
        pr = p.get("preco")
        it["preco"] = float(pr) if isinstance(pr, (int, float)) and not isinstance(pr, bool) and pr >= 0 else None
        pa = p.get("precoAntes")
        if it["preco"] is not None and isinstance(pa, (int, float)) and not isinstance(pa, bool) and pa > it["preco"]:
            it["precoAntes"] = float(pa)
        cor = p.get("cor")
        it["cor"] = cor if isinstance(cor, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", cor) else "#eadfd0"
        for campo, chave in (("desc", "desc"), ("uso", "uso"), ("selo", "badge")):
            if txt(p.get(campo), 600):
                it[chave] = txt(p.get(campo), 600)
        extras = []
        for n in (1, 2, 3):
            url = (fotos.get(f"{pid}_extra{n}") or {}).get("dataUrl")
            b = jpeg(url)
            if b:
                imagens[f"{pid}-extra-{n}.jpg"] = b
                extras.append(f"img/{pid}-extra-{n}.jpg")
                h.update(url.encode())
        if extras:
            it["extras"] = extras
        if p.get("disp") in ("breve", "esgotado"):
            it["disp"] = p["disp"]
        for tipo, suf in (("foto", ""), ("ficha", "-ficha")):
            url = (fotos.get(f"{pid}_{tipo}") or {}).get("dataUrl")
            b = jpeg(url)
            if b:
                imagens[f"{pid}{suf}.jpg"] = b
                it[tipo] = f"img/{pid}{suf}.jpg"
                h.update(url.encode())
        h.update(json.dumps(it, sort_keys=True, ensure_ascii=False).encode())
        itens.append(it)
    ids = {i["id"] for i in itens}
    bloco_prod = "/*@@PRODUTOS@@*/\nconst PRODUTOS = [\n" + ",\n".join("  " + js(i) for i in itens) + "\n];\n/*@@FIM PRODUTOS@@*/"
    bloco_cont = None
    if isinstance(cont, dict):
        banners = []
        for b in (cont.get("banners") or [])[:3]:
            if isinstance(b, dict):
                banners.append({"eyebrow": txt(b.get("eyebrow"), 80), "titulo": txt(b.get("titulo"), 120), "texto": txt(b.get("texto"), 240),
                                "botao": txt(b.get("botao"), 40), "destino": b.get("destino") if b.get("destino") in DESTINOS else "produtos"})
        so = cont.get("sobre") if isinstance(cont.get("sobre"), dict) else {}
        sobre = {"titulo": txt(so.get("titulo"), 80) or "Sobre a loja",
                 "texto": [txt(t) for t in (so.get("texto") or [])[:4] if txt(t)],
                 "foto": "",
                 "pilares": [{"t": txt(x.get("t"), 60), "d": txt(x.get("d"), 200)} for x in (so.get("pilares") or [])[:4] if isinstance(x, dict) and txt(x.get("t"))]}
        kits = []
        for k in (cont.get("kits") or [])[:12]:
            if not isinstance(k, dict):
                continue
            its = [i for i in (k.get("itens") or []) if i in ids]
            if len(its) < 2 or not txt(k.get("nome"), 80):
                continue
            kit = {"id": re.sub(r"[^a-z0-9-]+", "-", txt(k.get("id"), 60).lower()).strip("-") or f"kit-{len(kits)+1}", "nome": txt(k.get("nome"), 80), "desc": txt(k.get("desc"), 200), "itens": its}
            if isinstance(k.get("preco"), (int, float)) and not isinstance(k.get("preco"), bool) and k["preco"] > 0:
                kit["preco"] = float(k["preco"])
            kits.append(kit)
        faq = []
        for q in (cont.get("faq") or [])[:30]:
            if isinstance(q, dict) and txt(q.get("p"), 200) and txt(q.get("r")):
                e = {"p": txt(q.get("p"), 200), "r": txt(q.get("r"))}
                if q.get("l") in LINKS:
                    e["l"] = q["l"]
                faq.append(e)
        av = cont.get("aviso") if isinstance(cont.get("aviso"), dict) else {}
        aviso = ({"ativo": av.get("ativo") is not False, "texto": txt(av.get("texto"), 160)} if "aviso" in cont
                 else {"ativo": True, "texto": AVISO_PADRAO})
        ld = cont.get("loja") if isinstance(cont.get("loja"), dict) else {}
        loja = {"razao": txt(ld.get("razao"), 120), "cnpj": txt(ld.get("cnpj"), 24), "endereco": txt(ld.get("endereco"), 200), "horario": txt(ld.get("horario"), 80)}
        avals = []
        for r in (cont.get("avaliacoes") or [])[:30]:
            if isinstance(r, dict) and txt(r.get("texto"), 600) and txt(r.get("nome"), 80):
                avals.append({"titulo": txt(r.get("titulo"), 100), "texto": txt(r.get("texto"), 600), "nome": txt(r.get("nome"), 80)})
        ups = [None, None, None]
        for i in (1, 2, 3):
            d = jpeg((fotos.get(f"site_banner{i}") or {}).get("dataUrl"))
            if not d:
                continue
            imagens[f"banner-up-{i}.jpg"] = d
            h.update(d)
            e = {"foto": f"img/banner-up-{i}.jpg"}
            m = jpeg((fotos.get(f"site_banner{i}m") or {}).get("dataUrl"))
            if m:
                imagens[f"banner-up-{i}-m.jpg"] = m
                h.update(m)
                e["fotoM"] = f"img/banner-up-{i}-m.jpg"
            ups[i - 1] = e
        sp = jpeg((fotos.get("site_sobre") or {}).get("dataUrl"))
        if sp:
            imagens["sobre.jpg"] = sp
            h.update(sp)
            sobre["foto"] = "img/sobre.jpg"
        bloco_cont = ("/*@@CONTEUDO@@*/\n"
                      "const BANNERS_TXT = " + js(banners) + ";\n"
                      "const BANNERS_UP = " + js(ups) + ";\n"
                      "const SOBRE = " + js(sobre) + ";\n"
                      "const KITS = " + js(kits) + ";\n"
                      "const FAQ = " + js(faq) + ";\n"
                      "const AVISO = " + js(aviso) + ";\n"
                      "const LOJA_DADOS = " + js(loja) + ";\n"
                      "const AVALIACOES = " + js(avals) + ";\n"
                      "/*@@FIM CONTEUDO@@*/")
        h.update(bloco_cont.encode())
    return bloco_prod, bloco_cont, imagens, h.hexdigest(), len(itens), itens


def trocar(html, ini, fim, novo):
    a = html.find(ini)
    b = html.find(fim, a)
    if a < 0 or b < 0:
        raise SystemExit(f"marcador {ini} não encontrado no HTML")
    return html[:a] + novo + html[b + len(fim):]


def sintaxe_ok(html):
    m = re.search(r"<script>([\s\S]*)</script>", html)
    if not m or not shutil.which("node"):
        return True
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write("new Function(require('fs').readFileSync(process.argv[2],'utf8'))")
        chk = f.name
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(m.group(1))
        alvo = f.name
    return subprocess.run(["node", chk, alvo], capture_output=True).returncode == 0


# ---------- páginas estáticas por produto (para o Google) ----------
def esc(t):
    return _html.escape(str(t), quote=True)


def reais(v):
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def nome_completo(it, com_tam=True):
    t = " ".join(x for x in (it.get("marca"), it.get("nome")) if x)
    return t + (f" ({it['tam']})" if com_tam and it.get("tam") else "")


def descricao_meta(it):
    d = re.sub(r"\s+", " ", it.get("desc", "")).strip()
    if not d:
        return f"{nome_completo(it)} em Goiânia. Peça pelo WhatsApp na {LOJA['nome']}."
    if len(d) <= 155:
        return d
    return d[:155].rsplit(" ", 1)[0].rstrip(",.;: ") + "…"


def ld(obj):
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


MODELO_PAGINA = Template("""<!doctype html>
<html lang="pt-BR" translate="no">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>$titulo</title>
<meta name="description" content="$descricao">
<link rel="canonical" href="$url">
<meta property="og:type" content="product">
<meta property="og:locale" content="pt_BR">
<meta property="og:title" content="$titulo">
<meta property="og:description" content="$descricao">
<meta property="og:image" content="$og_img">
<meta property="og:url" content="$url">
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="#d2a57e">
<meta name="google" content="notranslate">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Ccircle cx='32' cy='32' r='32' fill='%23744c2b'/%3E%3Ctext x='32' y='43' font-family='Arial' font-size='34' font-weight='700' text-anchor='middle' fill='white'%3EK%3C/text%3E%3C/svg%3E">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="preload" as="style" href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;600;700&display=swap" onload="this.onload=null;this.rel='stylesheet'">
<noscript><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;600;700&display=swap"></noscript>
<style>
:root{--bg:#fbf8f4;--surface:#fff;--ink:#2b211b;--muted:#645549;--line:#e8ddd0;--brandtxt:#744c2b;--blush:#f3ebe1;--deep:#3b2d23;--deep-ink:#f8f1e8;--wa:#157a3d;--font:'Montserrat',system-ui,-apple-system,'Segoe UI',sans-serif}
@media (prefers-color-scheme:dark){:root{--bg:#1b1612;--surface:#251e18;--ink:#f4ece2;--muted:#c0b2a2;--line:#3a2f26;--brandtxt:#d2a57e;--blush:#2a221b;--deep:#120e0b;--deep-ink:#f4ece2;color-scheme:dark}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:400 15px/1.6 var(--font)}
a{color:inherit}
:focus-visible{outline:2px solid var(--brandtxt);outline-offset:3px}
.skip{position:absolute;left:12px;top:-60px;z-index:10;background:var(--ink);color:var(--bg);padding:12px 18px;border-radius:10px;font-weight:700;text-decoration:none}
.skip:focus{top:12px}
.wrap{max-width:1040px;margin-inline:auto;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
header{border-bottom:1px solid var(--line)}
header .wrap{display:flex;justify-content:space-between;align-items:center;gap:16px;padding-block:14px}
.brand{font-weight:700;font-size:1.5rem;letter-spacing:-.02em;color:var(--brandtxt);text-decoration:none}
header nav a{font-size:.85rem;font-weight:600;text-decoration:none}
.crumb{font-size:.8rem;color:var(--muted);padding-block:18px 8px}
.crumb a{color:var(--muted)}
.prod{display:grid;grid-template-columns:1fr 1fr;gap:36px;padding-block:12px 40px;align-items:start}
.pics{display:grid;gap:12px}
.pics img{width:100%;aspect-ratio:4/5;object-fit:cover;border-radius:16px;background:var(--blush);display:block}
.pics img.ficha{aspect-ratio:auto;object-fit:contain}
.cat{font-size:.72rem;letter-spacing:.16em;text-transform:uppercase;font-weight:600;color:var(--brandtxt);margin:0 0 6px}
h1{font-size:clamp(1.6rem,4vw,2.3rem);line-height:1.15;margin:0 0 8px;text-wrap:balance}
.tam{color:var(--muted);margin:0 0 14px}
.preco{font-size:1.7rem;font-weight:600;margin:0 0 4px;font-variant-numeric:tabular-nums}
.preco s{color:var(--muted);font-size:.6em;font-weight:400;margin-right:8px}
.preco em{font-style:normal;font-size:.4em;font-weight:700;background:#d2a57e;color:#2b1d14;border-radius:999px;padding:3px 9px;margin-left:8px;vertical-align:middle}
.disp{color:var(--muted);margin:0}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
h2{font-size:1rem;margin:22px 0 6px}
.txt{color:var(--muted);margin:0 0 10px;max-width:60ch}
.acts{display:flex;flex-wrap:wrap;gap:12px;margin-top:22px}
.btn{display:inline-flex;align-items:center;justify-content:center;text-decoration:none;font-size:.8rem;letter-spacing:.1em;text-transform:uppercase;font-weight:700;padding:15px 26px;border:2px solid var(--ink);border-radius:10px}
.btn.wa{background:var(--wa);border-color:var(--wa);color:#fff}
.mais{padding-block:8px 48px}
.mais h2{font-size:1.3rem;margin:0 0 14px}
.mais .row{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:16px}
.mais a{text-decoration:none;font-size:.85rem;font-weight:600;display:block}
.mais img{width:100%;aspect-ratio:4/5;object-fit:cover;border-radius:12px;background:var(--blush);display:block;margin-bottom:6px}
.mais span{display:block;color:var(--muted);font-weight:400}
footer{background:var(--deep);color:var(--deep-ink);padding:28px 0;font-size:.85rem}
footer p{margin:0 0 6px}
@media (min-width:761px){.info{position:sticky;top:16px}}
@media (max-width:760px){.prod{grid-template-columns:1fr;gap:20px}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;scroll-behavior:auto!important}}
</style>
<script type="application/ld+json">$ld_crumb</script>
$ld_produto</head>
<body>
<a class="skip" href="#conteudo">Pular para o conteúdo</a>
<header><div class="wrap"><a class="brand" href="../../">$loja_nome</a><nav aria-label="Principal"><a href="../../#produtos">Todos os produtos</a></nav></div></header>
<main id="conteudo" class="wrap">
<nav class="crumb" aria-label="Você está em"><a href="../../">Início</a> › <a href="../../#produtos">Produtos</a> › <span>$nome_curto</span></nav>
<article class="prod">
<div class="pics">
$imagens
</div>
<div class="info">
<p class="cat">$marca_cat</p>
<h1>$nome</h1>
$tam
<p class="preco">$preco</p>
$disp
$desc
$uso
<div class="acts"><a class="btn wa" href="$wa_link" target="_blank" rel="noopener">$wa_texto</a><a class="btn" href="../../#produto-$pid">Ver na loja</a></div>
</div>
</article>
$mais
</main>
<footer><div class="wrap"><p><strong>$loja_nome</strong> · Skincare coreano em Goiânia, GO</p><p>Pedidos pelo WhatsApp: <a href="https://wa.me/$whatsapp">$telefone</a> · <a href="https://instagram.com/$instagram">@$instagram</a></p></div></footer>
</body>
</html>
""")


def pagina_produto(it, todos):
    pid, url = it["id"], f"{BASE}/p/{it['id']}/"
    completo, curto = nome_completo(it), nome_completo(it, com_tam=False)
    titulo = f"{completo} | {LOJA['nome']}"
    if len(titulo) > 70:
        titulo = f"{curto} | {LOJA['nome']}"
    imgs, abs_imgs = [], []
    for chave, classe, alt in (("foto", "", completo), ("ficha", "ficha", f"Ficha completa de {completo}")):
        if it.get(chave):
            imgs.append(f'<img src="../../{esc(it[chave])}" alt="{esc(alt)}"' + (f' class="{classe}"' if classe else "") + (' loading="lazy" decoding="async"' if imgs else "") + ">")
            if chave == "foto":   # a ficha é um infográfico do fabricante: fica na página, mas não vai no JSON-LD
                abs_imgs.append(f"{BASE}/{it[chave]}")
    for n, ex in enumerate(it.get("extras", []), 1):
        imgs.append(f'<img src="../../{esc(ex)}" alt="{esc(completo)}, foto {n + 1}" loading="lazy" decoding="async">')
        abs_imgs.append(f"{BASE}/{ex}")
    disp, preco = it.get("disp"), it.get("preco")
    if preco is None:
        preco_html = "Em breve" if disp == "breve" else "Esgotado" if disp == "esgotado" else "Consulte o valor"
    elif it.get("precoAntes"):
        off = round((1 - preco / it["precoAntes"]) * 100)
        preco_html = f'<s><span class="sr">De </span>{reais(it["precoAntes"])}</s><span class="sr"> por </span>{reais(preco)}<em>-{off}%</em>'
    else:
        preco_html = reais(preco)
    if disp == "breve":
        disp_html = '<p class="disp">Ainda não chegou. Peça para ser avisada pelo WhatsApp quando chegar.</p>'
    elif disp == "esgotado":
        disp_html = '<p class="disp">Esgotado no momento. Peça para ser avisada pelo WhatsApp quando voltar.</p>'
    else:
        disp_html = ""
    if disp:
        msg, wa_texto = f"Olá! Quero ser avisada quando chegar: {completo}.", "Avise-me no WhatsApp"
    else:
        msg = f"Olá! Gostaria de pedir: {completo}" + (f" - {reais(preco)}" if preco is not None else "") + "."
        wa_texto = "Pedir pelo WhatsApp"
    mais = [o for o in todos if o["id"] != pid]
    i0 = next((k for k, o in enumerate(todos) if o["id"] == pid), 0)
    mais = [todos[(i0 + d) % len(todos)] for d in range(1, len(todos)) if todos[(i0 + d) % len(todos)]["id"] != pid][:3]
    mais_html = ""
    if mais:
        cards = "".join(f'<a href="../{esc(o["id"])}/">' + (f'<img src="../../{esc(o["foto"])}" alt="" loading="lazy" decoding="async">' if o.get("foto") else "")
                        + esc(nome_completo(o, False)) + "<span>" + (reais(o["preco"]) if o.get("preco") is not None else "Consulte o valor") + "</span></a>" for o in mais)
        mais_html = f'<section class="mais" aria-label="Outros produtos"><h2>Outros produtos</h2><div class="row">{cards}</div></section>'
    crumb = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Início", "item": BASE + "/"},
        {"@type": "ListItem", "position": 2, "name": curto, "item": url}]}
    ld_prod = ""
    if preco is not None and disp != "breve" and abs_imgs:
        d = {"@context": "https://schema.org", "@type": "Product", "name": completo, "sku": pid, "image": abs_imgs,
             "description": descricao_meta(it),
             "offers": {"@type": "Offer", "url": url, "priceCurrency": "BRL", "price": f"{preco:.2f}", "itemCondition": "https://schema.org/NewCondition",
                        "availability": "https://schema.org/OutOfStock" if disp == "esgotado" else "https://schema.org/InStock"}}
        if it.get("marca"):
            d["brand"] = {"@type": "Brand", "name": it["marca"]}
        ld_prod = f'<script type="application/ld+json">{ld(d)}</script>\n'
    return MODELO_PAGINA.substitute(
        titulo=esc(titulo), descricao=esc(descricao_meta(it)), url=esc(url), og_img=esc(abs_imgs[0] if abs_imgs else BASE + "/thumb.png"),
        ld_crumb=ld(crumb), ld_produto=ld_prod, loja_nome=esc(LOJA["nome"]), nome_curto=esc(curto),
        imagens="\n".join(imgs), marca_cat=esc(" · ".join(x for x in (it.get("marca"), it.get("cat")) if x)), nome=esc(curto),
        tam=f'<p class="tam">{esc(it["tam"])}</p>' if it.get("tam") else "", preco=preco_html, disp=disp_html,
        desc=f'<h2>Sobre o produto</h2><p class="txt">{esc(it["desc"])}</p>' if it.get("desc") else "",
        uso=f'<h2>Modo de uso</h2><p class="txt">{esc(it["uso"])}</p>' if it.get("uso") else "",
        wa_link=esc(f"https://wa.me/{LOJA['whatsapp']}?text={quote(msg, safe='')}"), wa_texto=wa_texto, pid=esc(pid),
        mais=mais_html, whatsapp=LOJA["whatsapp"], telefone=esc(LOJA["telefone"]), instagram=esc(LOJA["instagram"]))


def gerar_paginas(raiz, itens):
    """Grava raiz/p/<id>/index.html por produto, apaga as de produtos que saíram e refaz raiz/sitemap.xml."""
    pasta = os.path.join(raiz, "p")
    ids = {i["id"] for i in itens}
    os.makedirs(pasta, exist_ok=True)
    for nome in os.listdir(pasta):
        alvo = os.path.join(pasta, nome)
        if nome not in ids and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", nome) and os.path.isfile(os.path.join(alvo, "index.html")):
            shutil.rmtree(alvo)
    for it in itens:
        os.makedirs(os.path.join(pasta, it["id"]), exist_ok=True)
        with open(os.path.join(pasta, it["id"], "index.html"), "w", encoding="utf-8", newline="\n") as f:
            f.write(pagina_produto(it, itens))
    urls = [BASE + "/"] + [f"{BASE}/p/{i['id']}/" for i in itens]
    with open(os.path.join(raiz, "sitemap.xml"), "w", encoding="utf-8", newline="\n") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + "".join(f"  <url><loc>{esc(u)}</loc></url>\n" for u in urls) + "</urlset>\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--html", action="append", default=[])
    ap.add_argument("--img")
    ap.add_argument("--pages", help="raiz do site público (ex.: docs): gera p/<id>/index.html e sitemap.xml")
    ap.add_argument("--hash-only", action="store_true")
    a = ap.parse_args()
    prod, cont, imagens, hexa, n, itens = montar(a.data)
    if a.hash_only:
        print(hexa)
        return
    if not a.html or not a.img:
        raise SystemExit("--html e --img são obrigatórios")
    novos = []
    for caminho in a.html:
        with open(caminho, encoding="utf-8") as f:
            html = f.read()
        html = trocar(html, "/*@@PRODUTOS@@*/", "/*@@FIM PRODUTOS@@*/", prod)
        if cont:
            html = trocar(html, "/*@@CONTEUDO@@*/", "/*@@FIM CONTEUDO@@*/", cont)
        if not sintaxe_ok(html):
            raise SystemExit(f"o script de {caminho} ficou com erro de sintaxe; nada foi gravado")
        novos.append((caminho, html))
    os.makedirs(a.img, exist_ok=True)
    for nome, b in imagens.items():
        with open(os.path.join(a.img, nome), "wb") as f:
            f.write(b)
    for caminho, html in novos:
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(html)
    if a.pages:
        gerar_paginas(a.pages, itens)
    print(f"HASH={hexa}\nPRODUTOS={n}\nIMAGENS={len(imagens)}\nCONTEUDO={'sim' if cont else 'nao'}\nPAGINAS={n if a.pages else 0}")


if __name__ == "__main__":
    main()
