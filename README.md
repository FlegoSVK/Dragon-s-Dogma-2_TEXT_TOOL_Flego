# Dragon's Dogma 2 — TEXT TOOL (SK Lokalizačný nástroj)

Samostatný lokalizačný nástroj pre hru **Dragon's Dogma 2** (`Dragon's Dogma 2_TEXT_TOOL_Flego.exe` / `dd2_text_tool.py`) určený na automatickú extrakciu textov zo všetkých `.pak` archívov (základná hra + patche + všetky DLC), deduplikáciu a zjednotenie textov, opravu diakritiky v hernom fonte `francr.oft.1` (`40/40` SK+CZ znakov), spätný import prekladu a tvorbu hotových komunitných balíčkov na zdieľanie.

Nástroj pracuje **100 % natívne** priamo s binárnymi formátmi RE Engine (`KPKA v4` `.pak` s RSA-1024 + ZSTD/DEFLATE, `.msg.24` `GMSG` s CFB-XOR, `.oft.1` `FBFO` fonty) — **bez potreby sťahovať externé nástroje** (`REE.Unpacker`, `REE.Packer`, `REMSG_Converter`).

---

## Technické riešenie slovenskej lokalizácie (`dinput8.dll` vs. priame `.pak`)

Hra **Dragon's Dogma 2** obsahuje aktívnu ochranu integrity proti neoficiálne upraveným `.pak` súborom a voľným súborom v `natives\`. Preto komunitné preklady (CZ aj HU) využívajú **REFramework (`dinput8.dll`)** s funkciou `LooseFileLoader` a `IntegrityCheckBypass`.

Tento nástroj riešenie ešte vylepšuje v štyroch bodoch:
1. **Predkonfigurovaný `re2_fw_config.txt` (bez ručného klikania po štarte):** Pri inštalácii automaticky zapne `LooseFileLoader_Enabled=true`, `IntegrityCheckBypass_LoadPakDirectory=true`, `REFrameworkConfig_MenuOpen=false` a `REFrameworkConfig_RememberMenuState=true` (existujúci config hráča zachová a iba doplní potrebné prepínače).
2. **Kompletná oprava SK + CZ fontu (`francr.oft.1` → `40/40`):** Zatiaľ čo `Galant Normal`, `Galant Thin Bold`, `Elephant Wide Bold` a `BO-UDReiminPr6N-Medium` majú plných `40/40` znakov, font `francr.oft.1` má v origináli len `18/40` znakov. Nástroj ho automaticky opraví na **`40/40`** (`áäčďéíĺľňóôŕšťúýž ÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ` + `ěĚřŘůŮ`) a uloží náhľad do `PREKLAD_DATA\font_preview_sk.png`.
3. **Flexibilné hľadanie hry na inom disku:** Automaticky prehľadá Steam registre (`libraryfolders.vdf`, `appmanifest_2054970.acf`), všetky disky `C:`–`Z:` alebo si cestu vyžiada od používateľa a uloží do `dd2_tool_config.json`.
4. **Podpora budúcich DLC a neznámych súborov:**
   - Prehľadá všetky `re_chunk_*.pak`, `re_chunk_*.pak.patch_*.pak` aj `dlc\*.pak`.
   - Skenuje bajty `GMSG` v DLC a patch archívoch, takže nájde aj texty z nových DLC pridaných po vydaní nástroja.
   - Súbory s doteraz neznámym názvom v databáze sa extrahujú cez hash (`__unknown_dlc/<hash>.msg.24`) a pri importe automaticky zabalia do `pak_mods\re_chunk_000.pak.patch_999.pak`, ktorý REFramework načíta automaticky bez potreby poznať pôvodnú cestu.
   - Priebežne ukladá `PREKLAD_DATA\translation_memory.json`, takže po vydaní nového DLC stačí spustiť `--update-dlc` (`AKTUALIZOVAT_DLC.bat`) a existujúci preklad sa automaticky prenesie.

---

## Dvojfázové automatické ovládanie

### 1. spustenie — Extrakcia a kontrola fontov
*(spustí sa automaticky, ak chýba `ORIGINAL.TXT` alebo `PREKLAD.TXT`)*
1. Nájde hru Dragon's Dogma 2 na disku.
2. Skontroluje a otestuje všetkých 5 UI `.oft.1` fontov a vygeneruje `PREKLAD_DATA\font_preview_sk.png`.
3. Extrahuje všetky unikátne preložiteľné riadky zo všetkých `.msg.24` súborov (základná hra + všetky DLC) a uloží ich do `ORIGINAL.TXT` a `PREKLAD.TXT` (UTF-8 bez BOM).
4. Vytvorí `PREKLAD_DATA\unification_groups.txt` a `PREKLAD_DATA\extract_report.json`.

### 2.+ spustenie — Zjednotenie, import a tvorba komunitných balíčkov
*(spustí sa automaticky, ak existujú oba súbory `ORIGINAL.TXT` aj `PREKLAD.TXT`)*
1. Skontroluje zhodu počtu riadkov, herné tagy (`<COLOR>`, `<REF>`, `{0}`, ...) a voliteľný slovník `slovnik.txt` → `PREKLAD_DATA\qa_warnings.txt`.
2. Vykoná inteligentné zjednotenie textov (`PREKLAD_DATA\unification_report.txt` — napr. automaticky prenesie preklad základného termínu do obalených `<COLOR>...</COLOR>` alebo `VEĽKOPÍSMENOVÝCH` variantov).
3. Prekompiluje všetky `.msg.24` súbory a opraví `francr.oft.1` na `40/40`.
4. Zálohuje pôvodné súbory do `PREKLAD_DATA\backup_game_files\` a nainštaluje lokalizáciu (`dinput8.dll`, `re2_fw_config.txt`, `natives\stm\...`, prípadne `pak_mods\...`).
5. Vytvorí dva hotové komunitné balíčky v priečinku `DIST\`:
   - `DIST\DragonsDogma2_SK_Preklad.zip` — kompletný komunitný balíček s 1-klikovým inštalátorom `INSTALACIA_SK.bat` (auto-detekcia disku + záloha `_ZALOHA_ORIGINAL_SK\`) a `ODINSTALACIA_SK.bat`.
   - `DIST\DragonsDogma2_SK_Preklad_FLUFFY_MOD.zip` — balíček priamo pre **Fluffy Mod Manager** (`modinfo.ini` + `natives\`).

---

## Príkazový riadok (CLI)

| Prepínač | Popis |
| :--- | :--- |
| `--extract` | Vynúti fázu 1 (extrakcia `ORIGINAL.TXT` a `PREKLAD.TXT`) |
| `--import` | Vynúti fázu 2 (import prekladu a tvorba balíčkov v `DIST\`) |
| `--update-dlc` | Znova extrahuje texty po update/DLC a prenesie existujúce preklady z pamäte |
| `--unify` | Vykoná zjednotenie textov priamo v `PREKLAD.TXT` |
| `--check-fonts` | Skontroluje SK+CZ fonty a vygeneruje `PREKLAD_DATA\font_preview_sk.png` |
| `--restore` | Obnoví pôvodné súbory hry zo zálohy |
| `--self-test` | Nedeštruktívny test PAK dešifrovania, `.msg.24` round-tripu a `francr.oft.1` 40/40 |
| `--game-dir CESTA` | Manuálna cesta k priečinku hry |
| `--work-dir CESTA` | Alternatívny pracovný priečinok |
| `--out-dir CESTA` | Alternatívny výstupný priečinok (testovanie bez zásahu do hry) |
| `--deep-scan` | Prehľadá celý `re_chunk_000.pak` na neznáme `GMSG` súbory |
| `--no-auto-unify` | Vypne automatické zjednotenie obalených tagov |
| `--no-pause` | Nepozastaví okno po dokončení |

---

**Autor nástroja:** Flego
