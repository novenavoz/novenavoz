"""Genera albums.js y portadas/, y (con --repo) sube MP3 y ZIP a GitHub Releases."""
import argparse, json, re, shutil, subprocess, tempfile, unicodedata, zipfile
from pathlib import Path
from mutagen.mp3 import MP3
import base64
import miniaudio
import numpy as np

def espectro(mp3, destino, clave):
    """24 bandas, 10 veces por segundo, guardadas como un pequeño .js."""
    if destino.exists() or not mp3.stat().st_size:
        return
    d = miniaudio.decode(mp3.read_bytes(), nchannels=1, sample_rate=22050)
    x = np.asarray(d.samples, dtype=np.float32) / 32768
    x = np.pad(x, (0, 2048))
    cortes = np.unique(np.geomspace(4, 950, 25).astype(int), return_index=False)
    ventana = np.hanning(2048)
    filas = []
    for i in range(0, len(x) - 2048, 2205):
        f = np.abs(np.fft.rfft(x[i:i + 2048] * ventana))
        filas.append([f[a:max(b, a + 1)].mean() for a, b in zip(cortes[:-1], cortes[1:])])
    db = 20 * np.log10(np.array(filas) + 1e-6)
    v = np.clip((db - db.max() + 50) / 50 * 255, 0, 255).astype(np.uint8)
    destino.write_text(f'ESP["{clave}"]="{base64.b64encode(v.tobytes()).decode()}";', encoding="ascii")
from mutagen.id3 import ID3, ID3NoHeaderError

def caratula(carpeta):
    """Primera imagen incrustada en los MP3 del álbum: (datos, extensión)."""
    for f in sorted(carpeta.glob("*.mp3")):
        try:
            fotos = ID3(f).getall("APIC")
        except ID3NoHeaderError:
            continue
        if fotos:
            foto = next((x for x in fotos if x.type == 3), fotos[0])  # 3 = portada
            return foto.data, ".png" if foto.data.startswith(b"\x89PNG") else ".jpg"
    return None

def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")

p = argparse.ArgumentParser()
p.add_argument("musica", type=Path, help="carpeta con los álbumes")
p.add_argument("--repo", help="usuario/repositorio (sin esto, solo prueba local)")
p.add_argument("--solo", help="procesar un único álbum (nombre sin el año)")
p.add_argument("--quitar", help="quitar un álbum de la web (nombre sin el año)")
args = p.parse_args()
web = Path(__file__).parent

if args.quitar:
    fichero = web / "albums.js"
    lista = json.loads(fichero.read_text(encoding="utf-8")[len("window.ALBUMS="):-1])
    fuera = [x for x in lista if x["titulo"].lower() == args.quitar.lower()]
    if not fuera:
        raise SystemExit(f"Ese álbum no está en la web: {args.quitar}")
    for x in fuera:
        if x["portada"]:
            (web / x["portada"]).unlink(missing_ok=True)
        for t in x["temas"]:
            (web / "espectros" / (t["esp"] + ".js")).unlink(missing_ok=True)
        if args.repo:
            subprocess.run(["gh", "release", "delete", slug(x["titulo"]), "-R", args.repo, "--yes", "--cleanup-tag"])
    lista = [x for x in lista if x not in fuera]
    fichero.write_text("window.ALBUMS=" + json.dumps(lista, ensure_ascii=False, indent=1) + ";", encoding="utf-8")
    raise SystemExit(f"Quitado. Quedan {len(lista)} álbumes.")
(web / "portadas").mkdir(exist_ok=True)
(web / "espectros").mkdir(exist_ok=True)
albums = []

for carpeta in sorted(args.musica.iterdir()):
    m = re.match(r"(.+?)\s*\((\d{4})\)$", carpeta.name)
    if not carpeta.is_dir() or not m:
        continue
    titulo, anio = m[1], int(m[2])
    if args.solo and args.solo.lower() != titulo.lower():
        continue
    tag = slug(titulo)
    album = {"titulo": titulo, "anio": anio, "portada": "", "zip": "", "temas": []}
    imagenes = sorted(f for f in carpeta.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    fondos = [f for f in imagenes if f.stem.lower().endswith("_fondo")]
    imagenes = [f for f in imagenes if f not in fondos]
    if fondos:
        destino = web / "portadas" / (tag + "_fondo" + fondos[0].suffix.lower())
        shutil.copy(fondos[0], destino)
        album["fondo"] = "portadas/" + destino.name
    # fondos colocados directamente en la carpeta portadas
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        if (web / "portadas" / (tag + "_fondo" + ext)).exists():
            album["fondo"] = f"portadas/{tag}_fondo{ext}"
            break
    if imagenes:
        destino = web / "portadas" / (tag + imagenes[0].suffix.lower())
        shutil.copy(imagenes[0], destino)
        album["portada"] = "portadas/" + destino.name
    elif (incrustada := caratula(carpeta)):
        destino = web / "portadas" / (tag + incrustada[1])
        destino.write_bytes(incrustada[0])
        album["portada"] = "portadas/" + destino.name
    else:
        print("Sin carátula:", carpeta.name)
    with tempfile.TemporaryDirectory() as tmp:
        subir = []
        for f in sorted(carpeta.glob("*.mp3")):
            t = re.match(r"(\d+)[\s.\-]+(.+)", f.stem)
            num, nombre = (t[1], t[2]) if t else ("00", f.stem)
            asset = f"{tag}-{num}-{slug(nombre)}.mp3"
            url = f.resolve().as_uri()
            if args.repo:
                url = f"https://github.com/{args.repo}/releases/download/{tag}/{asset}"
                subir.append(shutil.copy(f, Path(tmp) / asset))
            clave = asset[:-4]
            print("  ", nombre)
            espectro(f, web / "espectros" / (clave + ".js"), clave)
            album["temas"].append({"titulo": nombre, "url": url, "esp": clave, "dur": round(MP3(f).info.length) if f.stat().st_size else 0})
        if args.repo and subir:
            z = Path(tmp) / f"{tag}.zip"
            with zipfile.ZipFile(z, "w") as zf:
                for f in subir:
                    zf.write(f, Path(f).name)
            album["zip"] = f"https://github.com/{args.repo}/releases/download/{tag}/{z.name}"
            r = subprocess.run(["gh", "release", "view", tag, "-R", args.repo, "--json", "assets"], capture_output=True, text=True, encoding="utf-8")
            if r.returncode:
                subprocess.run(["gh", "release", "create", tag, "-R", args.repo, "-t", f"{titulo} ({anio})", "-n", ""], check=True)
                subidos = {}
            else:
                subidos = {x["name"]: x["size"] for x in json.loads(r.stdout)["assets"]}
            nuevos = [f for f in subir if subidos.get(Path(f).name) != Path(f).stat().st_size]
            if nuevos or z.name not in subidos:
                print("Subiendo", titulo)
                subprocess.run(["gh", "release", "upload", tag, *map(str, nuevos), str(z), "-R", args.repo, "--clobber"], check=True)
            else:
                print("Ya subido:", titulo)
    albums.append(album)

if args.solo:
    if not albums:
        raise SystemExit(f"No encuentro el álbum: {args.solo}")
    anterior = web / "albums.js"
    if anterior.exists():
        previos = json.loads(anterior.read_text(encoding="utf-8")[len("window.ALBUMS="):-1])
        nuevos_titulos = {a["titulo"] for a in albums}
        albums += [a for a in previos if a["titulo"] not in nuevos_titulos
                   and not (args.repo and any(t["url"].startswith("file:") for t in a["temas"]))]
albums.sort(key=lambda a: a["anio"], reverse=True)
(web / "albums.js").write_text("window.ALBUMS=" + json.dumps(albums, ensure_ascii=False, indent=1) + ";", encoding="utf-8")
print(len(albums), "álbumes en albums.js")
