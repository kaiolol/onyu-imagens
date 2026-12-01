#!/usr/bin/env python3
"""Copia o catálogo e os textos do painel para o HTML do site.

Uso:
  sync_site.py --data DIR --hash-only
  sync_site.py --data DIR --html ARQUIVO [--html OUTRO] --img PASTA_IMG

DIR é a pasta salva pelo ArtifactData (action list, out_dir), com as pastas
produtos/, fotos/ e conteudo/. Os blocos entre os marcadores /*@@PRODUTOS@@*/ e
/*@@CONTEUDO@@*/ do HTML são substituídos. Nada mais no arquivo é alterado.
"""
import argparse, base64, hashlib, json, os, re, shutil, subprocess, sys, tempfile

DESTINOS = {"produtos", "kits", "rotina", "pele", "faq", "sobre"}
LINKS = {"envio", "troca", "privacidade"}
MAX = {"curto": 160, "texto": 1200}
AVISO_PADRAO = "Pedidos pelo WhatsApp · Frete e pagamento combinados na conversa"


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
    prods = carregar(os.path.join(dados_dir, "produtos"))
    fotos = carregar(os.path.join(dados_dir, "fotos"))
    cont = carregar(os.path.join(dados_dir, "conteudo")).get("principal")
    h = hashlib.sha256()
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
    return bloco_prod, bloco_cont, imagens, h.hexdigest(), len(itens)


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--html", action="append", default=[])
    ap.add_argument("--img")
    ap.add_argument("--hash-only", action="store_true")
    a = ap.parse_args()
    prod, cont, imagens, hexa, n = montar(a.data)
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
    print(f"HASH={hexa}\nPRODUTOS={n}\nIMAGENS={len(imagens)}\nCONTEUDO={'sim' if cont else 'nao'}")


if __name__ == "__main__":
    main()
