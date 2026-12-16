# HittaJulen

Lokal AI-driven bildsökning för ditt eget fotoarkiv — sök fritt på **svenska** eller **engelska** (t.ex. *"julbilder"*, *"hundar"*, *"sommar vid sjön"*, *"födelsedag och tårta"*) och lista matchande filer utan att röra originalen.

## Funktioner
- **100 % lokalt & skrivskyddat** – inga bilder lämnar din dator och originalmappen flyttas, ändras eller kopieras aldrig.
- **Svenska & engelska sökord** – drivs av Google **SigLIP 2** (`google/siglip2-so400m-patch16-256`) med stöd för NVIDIA GPU (CUDA), Apple Silicon (MPS) och CPU.
- **Hoppar automatiskt över skärmdumpar med text** – kombinerar EXIF-kamerametadata och visuell AI-klassificering så chattar, webbsidor och app-skärmdumpar exkluderas medan riktiga kamerafoton alltid bevaras.
- **Galleri + Fillista** – växla mellan bildgalleri och ren fillista med fullständiga sökvägar, filtrera på år och träffsäkerhet, uteslut ord, hitta visuellt liknande bilder, öppna filen direkt i Utforskaren/Finder eller exportera listan som `.txt` / `.csv`.
- **Inkrementell & pausbar indexering** – framsteg sparas löpande i lokal SQLite + float16-vektorfil. Nya foton som läggs till senare indexeras snabbt.

## Kom igång (Windows – 1 klick)
1. Installera [Python 3.12](https://www.python.org/downloads/) (kryssa i **Add python.exe to PATH**).
2. Ladda ner eller klona detta repo:
   ```bash
   git clone https://github.com/grasberg/HittaJulen.git
   cd HittaJulen
   ```
3. Dubbelklicka på **`start.bat`**.
   - Första gången skapas automatiskt en lokal `.venv` och nödvändiga paket installeras (med CUDA-stöd automatiskt om du har ett NVIDIA-grafikkort).
   - Webbläsaren öppnas på `http://127.0.0.1:8765`.
4. Klicka på **Byt mapp** uppe till vänster för att välja din bildmapp och klicka sedan på **Indexera bilder**.
   - Första gången laddas AI-modellen (ca 2,3 GB) ner från Hugging Face till din lokala cache.
   - Du kan börja söka redan medan indexeringen pågår!

## Kom igång (macOS / Linux)
```bash
git clone https://github.com/grasberg/HittaJulen.git
cd HittaJulen
chmod +x start.sh
./start.sh
```

## Kommandoradsindexering (valfritt)
Du kan även indexera direkt i terminalen:
```bash
python index_cli.py --root "C:\Sökväg\Till\Dina\Bilder"
```
Tryck `Ctrl+C` när som helst för att pausa — indexeringen fortsätter där den slutade nästa gång. Vill du inkludera textskärmdumpar kan du lägga till flaggan `--include-text-screenshots`.

## Integritet & lagring
All lokal indexdata och cachelagrade miniatyrbilder sparas enbart under den lokala mappen `data/` (som är exkluderad i `.gitignore`). Din bildkatalog öppnas enbart i skrivskyddat läge.

## Köra och vidareutveckla med ChatGPT (eller andra AI-verktyg)

Eftersom **HittaJulen** söker i dina privata bilder på din egen hårddisk körs själva programmet alltid **lokalt på din dator** (dina bilder laddas aldrig upp till ChatGPT). Däremot kan du använda **ChatGPT** både som guide för att få igång projektet och för att bygga nya funktioner utan att behöva kunna programmera själv.

### 1. Vidareutveckla direkt via GitHub + ChatGPT (Codex / GitHub-koppling)
Det smidigaste sättet om du vill ändra kod och lägga till nya funktioner:
1. Klicka på **Fork** högst upp på `https://github.com/grasberg/HittaJulen` för att skapa din egen kopia på ditt GitHub-konto.
2. Öppna **ChatGPT** → gå till **Codex** (eller koppla ditt GitHub-konto i ChatGPT) och välj ditt forkade repo `HittaJulen`.
3. Skriv på vanlig svenska vad du vill bygga eller ändra. ChatGPT läser koden, gör ändringarna och skapar en **Pull Request** på GitHub.
4. Godkänn ändringen på GitHub och hämta ner den till din dator:
   ```bash
   git pull
   ```
5. Starta om `start.bat` (eller `./start.sh`) så har du de nya funktionerna direkt lokalt!

### 2. Få hjälp att installera & felsöka i vanlig ChatGPT (webb eller desktop-app)
Om du vill ha steg-för-steg-hjälp direkt i en vanlig ChatGPT-chatt:
- **ChatGPT på webben**: Klistra in länken `https://github.com/grasberg/HittaJulen` (eller ladda upp en enskild fil, t.ex. `server.py` eller `static/app.js`) och be ChatGPT guida dig utifrån ditt operativsystem (Windows/Mac/Linux).
- **ChatGPT Desktop-appen ("Work with Apps")**: Öppna projektmappen i t.ex. VS Code eller Terminal/PowerShell och koppla ChatGPT-appen dit — då kan ChatGPT se koden och eventuella felmeddelanden i realtid medan du testar lokalt.
- Fungerar lika bra med andra AI-kodverktyg som **Antigravity**, **Cursor**, **Claude Code** eller **GitHub Copilot**.

### Exempel på promptar att klistra in i ChatGPT
- **Kom igång på din dator:**
  > *"Jag vill köra GitHub-projektet https://github.com/grasberg/HittaJulen lokalt på min dator (Windows 11 / macOS). Guida mig steg för steg och hjälp mig om något felmeddelande dyker upp."*
- **Lägg till iPhone-bilder (`.heic`):**
  > *"Lägg till stöd för `.heic`- och `.heif`-bilder med `pillow-heif` i `config.py`, `indexer.py`, `thumbs.py`, `server.py` och `requirements.txt`."*
- **Lägg till valfri kopiering till målmapp:**
  > *"Lägg till kryssrutor på bilderna i `static/app.js` och en knapp för att kopiera markerade bilder till en valfri målmapp (utan att någonsin radera eller flytta originalfilerna)."*
- **Lägg till videostöd:**
  > *"Utöka `indexer.py` så att även `.mp4`- och `.mov`-videor indexeras genom att ta en nyckelbild mitt i klippet."*

### Projektstruktur (bra att känna till vid vidareutveckling)
| Fil | Ansvar |
| --- | --- |
| `config.py` | Inställningar (modellval, filändelser, batchstorlek, port) |
| `engine.py` | AI-modellen (SigLIP 2), sökvektorer och filter för textskärmdumpar |
| `indexer.py` | Flertrådad, skrivskyddad bakgrundsindexerare och EXIF-läsning |
| `storage.py` | SQLite-databas + snabb vektorsökning i RAM (`embeddings.f16`) |
| `thumbs.py` | Lokal WebP-miniatyrcache |
| `server.py` | FastAPI-backend (sökning, mappväljare, export, öppna i Utforskaren) |
| `static/index.html`, `styles.css`, `app.js` | Webbgränssnittet (galleri, fillista, ljuslåda, filter) |

## Licens
MIT – se [LICENSE](LICENSE).
