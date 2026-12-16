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

## Licens
MIT – se [LICENSE](LICENSE).
