# Raw judging-program sources

Publicly posted judging programs, downloaded 2026-11-03. Untrusted input: parse only, never execute.

## Jack Bradshaw Dog Show Superintendents (`bradshaw/`)

Parsed (`ingest/bradshaw.py`, `manifest.csv`).
URL pattern: `https://www.jbradshaw.com/<id>/jp.pdf`

- 50.pdf — Sir Francis Drake KC
- 450.pdf — (452 was an identical copy; dropped)
- 490.pdf — Del Sur KC
- 603.pdf — KC of Palm Springs, Jan 3–4 2026
- 843.pdf — Tucson KC / Greater Sierra Vista KC, Nov 2025
- 937.pdf — KC of Palm Springs
- 943.pdf — KC of Palm Springs, Jan 4 2024

## Baray (`baray/`)

URL pattern: `https://baray-production-storage.s3.us-west-2.amazonaws.com/judging_program/<key>.pdf`
Downloaded 2026-11-04. Parsed (`ingest/baray.py`, `manifest.csv`). Letter-size pages (one legal-size),
ring listings in three columns; the cover and back pages carry show information, maps and RV parking.
None publishes the group order ("Group Order will be announced").

- 0IsweiQquNV4n5MuNiFsEKR8yAbJ31RpKPpm0jiV.pdf — Janesville-Beloit KC, Jefferson WI, Sat–Sun May 3–4 2025
  (2 all-breed days; Welsh Springer designated specialty Sat); show hours 6 AM–6 PM
- 4YJEhgiGYwDc6QnbhkxIq4CyIjMt1BWvdyPhom8a.pdf — Mt. Bachelor KC, Redmond OR, Fri–Sun Aug 22–24 2025
  (3 all-breed days; revised for judge changes); show hours 6 AM–8 PM
- dc8qgX0HRX373VJ6SGb7aBCzxpieGK9I8POcHF3N.pdf — Memorial Day Cluster, Spokane WA area, May 21–25 2026:
  Spokane KC Fri–Sat May 22–23 and Coeur d'Alene Dog Fanciers Sun–Mon May 24–25 (4 all-breed days;
  Thursday is an NOHS regional and obedience/rally only); show hours 7 AM–7 PM
- t0XbmdUPfPT4AAHS9zG16v8g8CzY6KGvy1aFBr9F.pdf — Clackamas KC, Hillsboro OR, Fri–Sun June 19–21 2026
  (3 all-breed days; Boston Terrier designated specialty Fri, Airedale Sat); legal-size pages; show hours
  6 AM–8 PM

## Rau Dog Shows (`rau/`)

Parsed (`ingest/rau.py`, `manifest.csv`) except Brookhaven, whose groups are judged in the breed rings.

- <https://raudogshows.com/wp-content/uploads/Brookhaven-2024-JP-2.pdf>
- <https://raudogshows.com/wp-content/uploads/Twin-Brooks-2024-JP-Mon.pdf>
- <https://www.raudogshows.com/wp-content/uploads/KC-Anne-Arundel-Carroll-KC-2024-JP-Thurs.pdf>
- <https://www.raudogshows.com/wp-content/uploads/KC-Anne-Arundel-Carroll-KC-2024-JP-Fri.pdf>

## MB-F / InfoDog (`mbf/`)

Downloaded 2026-11-21. Parsed (`ingest/mbf.py`, `manifest.csv`). URL pattern: `https://pdf.infodog.com/jps/<n>/jpg<n>.pdf`
(the number is reused from year to year, so a URL serves the latest program).

- jpg1134.pdf — Furniture City KC, Winston-Salem NC, Sun Nov 8 2026: 690 dogs, 138 breeds/varieties; show hours 7 AM–7 PM
- jpg328.pdf — Ingham County KC, Lansing MI, Sun Nov 29 2026: 1040 dogs, 150 breeds/varieties; show hours 6 AM–10 PM

## Jack Onofrio Dog Shows (`onofrio/`)

Downloaded 2026-11-21. Parsed (`ingest/onofrio.py`, `manifest.csv`).
URL pattern: `https://www.onofrio.com/jp/<code>jp.pdf`, linked from
`https://www.onofrio.com/execpgm/fndindex?page=JP0000000000@@`; past years' programs are not kept there.
One file per cluster, with every show's program in it.

- xcnr126jp.pdf — Conroe KC, Conroe TX, Sat–Mon Nov 28–30 2026 (1,139, 1,124 and 929 breed entries), with
  designated specialties (Leonberger, Boston Terrier) and a concurrent Saluki specialty; Friday's specialties
  and Hound and Terrier group shows are not all-breed. Show hours 6 AM–8 PM (Friday 9 PM)
- xcob126jp.pdf — Council Bluffs KC, Council Bluffs IA, Sat–Sun Nov 21–22 2026 (672 and 663 breed entries),
  with concurrent Afghan Hound and Boxer specialties; show hours 6 AM–6 PM

## Misc (`misc/`)

- mid-kentucky-kc-2023-03-16-excerpt.pdf — pages 15–20 of Mid-Kentucky KC 2023 catalog (breed rings only;
  no group/BIS page). Recovered from this repo's history.
