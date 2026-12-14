# ═══════════════════════════════════════════════════════
# KHABAR — Scraper v14  (current: v14.43)
# Built on v13. Changes:
#  v14.1  DeFacto integration via PartialIndexScrollResult API
#         No proxy required — plain GET, follows NextDataUrl chain
#         Size enrichment pass (SIZE_CAP=10, same pattern as LCW)
#  v14.2  Fixed parse_defacto_sizes: real HTML uses data-size on <button>
#         with class "is-no-stock" for OOS — not data-value on <li>
#  v14.3  Snapshot pre-load changed from single .limit(20000) query to paginated
#         .range() loop — PostgREST ignores .limit() above 1000, partial index
#         blocks upsert ON CONFLICT, so insert is safe when pre-load is exhaustive
#  v14.4  DeFacto size source changed from HTML parsing to CombinProductListByProductLongCode
#         batch API — sizes populated inline per catalog page, no SIZE_CAP crawl needed
#  v14.5  Fixed backfill query: add products!inner(brand) join for brand filter
#  v14.6  LCW size parser switched from CSS-class HTML to embedded JSON.
#         Pages contain cartOperationViewModel + optimizedDetailModel with full
#         per-size stock + price data. SIZE_CAP raised to 65 (still <1GB/month
#         since pages are 60 KB gzipped, not 172 KB decoded). Dedupe by URL stem
#         eliminates redundant fetches. Backfill completes in ~86 days.
#  v14.7  SYSTEM AUDIT FIXES — detection & alert engine repair:
#         • load_last_prices() now paginates (.range loop). It was capped at the
#           PostgREST 1000-row default, so ~95% of the catalog never received a
#           price baseline → every observation logged as a directionless event and
#           no real drop was ever detected/alerted. This was the root cause of the
#           price_events flood and the dead alert pipeline.
#         • First-sighting no longer writes a direction=NULL event; it seeds the
#           in-memory baseline silently (the snapshot already stores the price).
#         • Removed the inverted ">5-day last_updated_at" alert gate that could
#           never be true for a daily scraper (it blocked every alert). Alerts now
#           fire on a genuine down-transition below first_observed_price.
#         • Added MIN_ALERT_DISCOUNT_PCT (10%) quality floor on alerts.
#         • Restored the rolling 30-day purge of price_events (was dropped in v14).
#  v14.8  Price-change detection moved from per-variant to PER-PRODUCT. Fixing the
#         1000-row cap in v14.7 exposed a latent flip-flop: variants of a
#         multi-price product were each compared against the product's median
#         snapshot with the baseline mutating mid-loop, manufacturing phantom
#         up/down events (e.g. 219 mens_club "down" events from 86 products in one
#         run). Detection now computes one representative price per product via
#         product_repr_price() — the SAME median build_snapshot_rows stores — and
#         emits at most one event per product per run. Alerts now fan out across a
#         product's in-stock sizes. Stockout detection stays per-variant.
#  v14.9  LCW cross-page colour-split fix. LCW paginates by OptionId, so one
#         model's colours can span multiple catalog pages; per-page detection saw
#         partial colour sets and emitted symmetric phantom down/up round-trips
#         (e.g. 1099->599 then 599->1099 minutes apart in one run), which also
#         created false flash-sale flags. The scraper now accumulates every colour
#         of a model across the whole crawl and runs snapshot + price detection
#         ONCE, on the complete set, yielding a stable median. Stockout detection
#         remains per-page/per-variant. Shopify and DeFacto were unaffected (their
#         variants never split across pages).
#  v14.10 Snapshot now tracks the latest price each day, not just the first. For
#         brands scraped multiple times daily (Shopify, DeFacto), a sale starting
#         after the day's first run left the snapshot frozen at the pre-sale price,
#         so every later run re-fired the same drop against the stale baseline
#         (738 products primed to double-count on one observed run). sync_snapshot_price()
#         updates the day's snapshot to the new price after each real change, so a
#         drop is recorded once and the warehouse holds the day's latest price.
#  v14.11 Added two Shopify brands: Carina (carina.eg, women's basics/sleepwear)
#         and 2S Egypt (www.2segypt.com, family homewear/pajamas). Both expose the
#         standard /products.json endpoint, so they route through the existing
#         scrape_shopify engine with no new parsing code; the shared CATEGORY_MAP
#         taxonomy normalizes their catalogs automatically. No proxy needed — they
#         join the SCRAPE_TARGET=shopify group that runs alongside DeFacto.
#  v14.12 Brand expansion + a resilience fix:
#         • Added Andora (andoraeg.com) and Cizaro (cizaro.NET — the .com is an
#           unrelated POS/ERP vendor) as Shopify brands.
#         • Added Mobaco (mobaco.com) on a NEW WooCommerce engine that reads the
#           public Store API (/wp-json/wc/store/v1/products). Product-level price
#           + sale detection; per-size stock inherited from the product (coarse),
#           same pattern as DeFacto. currency_minor_unit is read from the response
#           (never hardcoded) and prices are sanity-bounded so a bad parse cannot
#           poison a baseline. New SCRAPE_TARGET=mobaco allows an isolated
#           validation run before it joins the daily no-proxy group.
#         • load_last_prices() now falls back to the most recent snapshot day in a
#           14-day window instead of only today/yesterday. A single missed daily
#           run (e.g. GitHub skipping LCW's slot) previously left the next run with
#           no baseline, silently re-seeding the whole catalog and detecting zero
#           changes for that day. It now compares against the last day with data.
#  v14.13 Three fixes from the post-v14.12 review:
#         • LCW colours now stored in English. LCW's ColorImageUrl filenames are
#           Turkish (siyah/beyaz/lacivert/...), and that's what we'd been storing.
#           Added LCW_COLOR_TR_EN translation dict + normalize_lcw_color() applied
#           at both catalog write and size-backfill so colour-by-brand queries
#           don't need per-brand normalisation downstream.
#         • LCW size backfill now rescues NULL colours. When the catalog couldn't
#           extract a colour (no ColorImageUrl + no MainColorHexCode), the size
#           pass left children with size populated but color=NULL. It now reads
#           cartOperationViewModel.Color from the product page JSON it already
#           fetches, normalises it, and writes it back to the parent row too.
#         • check_domain() pre-flight is now skipped for the woocommerce engine.
#           Mobaco's WordPress homepage rejected the bare "Mozilla/5.0" UA used
#           by the pre-flight, blocking the entire brand from running. Same
#           bypass already existed for lcw_proxy and defacto.
#  v14.14 Three efficiency + resilience fixes from the post-v14.13 review:
#         • FOP-write gating across ALL FOUR engines (Shopify, LCW, DeFacto,
#           WooCommerce). Previously we issued the idempotent
#               UPDATE products SET first_observed_price=$1
#               WHERE id=$2 AND first_observed_price IS NULL
#           on every product, every run. The WHERE clause made it safely no-op
#           on the server, but the network round-trip happened anyway —
#           ~31,000 wasted calls per run. Now each engine pre-loads the set of
#           product_ids that already have FOP set (load_products_with_fop)
#           and only issues the UPDATE for genuinely new products. FOP itself
#           is unchanged: still the honest baseline that never overwrites.
#         • DeFacto size-write gating. The inline size pass was fetching +
#           rewriting sizes for the FULL catalog every run (~23,500 redundant
#           rewrites/run), even though almost every variant already had its
#           size populated from a previous run. It now skips variants whose
#           prev_stock_state row already has a non-null size; the end-of-run
#           backfill block still catches any stragglers, so coverage doesn't
#           regress — only the redundant work goes away.
#         • Mobaco (WooCommerce) per-product resilience. The four per-product
#           loops inside scrape_woocommerce are now individually try/excepted
#           so one malformed item is skipped (with a real traceback for
#           diagnosis) instead of crashing the whole brand. Same fault-isolation
#           pattern the orchestrator already applies at the brand level, now
#           applied at the item level inside the most fragile engine.
#  v14.15 2S Egypt Arabic → English colour normalisation. 2S Egypt publishes
#         colour names in Arabic, so its variant.color values were being stored
#         in Arabic while every other brand stores English — breaking the
#         cross-brand colour queries the playbook depends on. Added
#         ARABIC_COLOR_AR_EN + normalize_arabic_color(), exactly parallel to the
#         LCW Turkish map, and a one-line ARABIC_COLOR_BRANDS opt-in set so the
#         Shopify engine only routes Arabic-catalog brands through it. Unknown
#         values pass through untouched, so an unmapped colour surfaces in the
#         data (visible, addable to the dict) rather than being silently dropped.
#  v14.16 Mobaco image-field crash fixed. The WooCommerce Store API usually
#         returns `images` as a list, but some Mobaco products return it as a
#         dict; the old `(p.get("images") or [{}])[0]` indexed that dict with
#         [0] and raised KeyError: 0, which — thanks to the v14.14 per-product
#         guard — skipped the whole product instead of crashing the brand. Two
#         products (1207002, 1204625) were being dropped each run over nothing
#         but a thumbnail. Replaced with _woo_first_image(), which handles list,
#         dict, string, empty, and missing shapes without ever raising. The two
#         lost products are recovered on the next run.
#  v14.17 EGRESS REDUCTION — eliminated the redundant per-brand FOP read.
#         load_products_with_fop() issued a SECOND full-catalog read of the
#         products table for every brand on every run, purely to learn which
#         products already had first_observed_price. That information is
#         already implied by the variant preload scrape_brand() runs at the top
#         of every brand: any product that already has a variant row has been
#         scraped before, so its first_observed_price was set on first sighting.
#         We now add product_id to that existing preload SELECT and derive
#         fop_done_ids from it IN MEMORY — removing one catalog-sized read per
#         brand per run with zero behaviour change. The DB keeps its
#         `WHERE first_observed_price IS NULL` guard, so the baseline still can
#         never be overwritten. load_products_with_fop() is removed; the four
#         engines now receive fop_done_ids as a parameter instead of loading it.
#         Paired with cutting the Shopify schedule from 4x to 3x daily, this is
#         the change that pulls monthly egress back under the 5 GB free-tier cap.
#  v14.18 Two fixes — pagination safety + the Sisyphean size-overwrite loop.
#
#         PAGINATION: added an empty-page retry guard to Shopify's ?page=N loop.
#         Shopify's storefront /products.json endpoint occasionally returns a
#         transient empty page mid-catalog, which made the old `if not products:
#         break` conclude the catalog had ended and silently under-scrape (e.g.
#         dalydress returning 1,272 of ~5,400 products on one observed run). The
#         fix retries the same page once after a 3-second delay before trusting
#         the empty result. Pagination stays on ?page=N (since_id does NOT work
#         on the public storefront endpoint — it's an Admin API parameter that
#         the storefront silently ignores, causing an infinite loop).
#
#         SIZE-OVERWRITE FIX: DeFacto and LCW variant upserts no longer include
#         `"size": None` in the payload. These engines get size data from a
#         SEPARATE API (CombinProductList for DeFacto, product-page JSON for
#         LCW), not from the catalog listing. Including size=None made the
#         upsert's ON CONFLICT SET clause overwrite sizes that a previous run's
#         inline/backfill pass had already populated — forcing the backfill to
#         redo ~5,000 variants every run (~1h40m wasted). Omitting the key means
#         the SET clause skips the column, preserving existing values. New
#         variants get NULL by default (correct — inline/backfill will populate
#         them). This also unblocks LCW's size backfill, which was fighting the
#         same losing battle at SIZE_CAP=65/day and could never make progress.
#  v14.19 Color-from-title extraction for Tree and Cizaro (see COLOR_FROM_TITLE_BRANDS
#         block below) — both publish each colourway as a separate product rather
#         than a variant option, so colour only exists in the product title.
#         Also: WooCommerce (Mobaco) rewrite to fetch real per-variation stock/price
#         from /products/{id}/variations instead of trusting the parent product's
#         blanket is_in_stock flag.
#  v14.20 Widened retry backoff (3→5 attempts, longer max delay, jitter, Retry-After
#         honoring) after a real run showed Carina/2S Egypt/Andora/Cizaro/Mobaco all
#         failing with 503/429 in the same run — confirmed shared-IP rate-limiting,
#         not independent outages. Also: end-of-run retry pass for brands that scanned
#         0 products, and inter-brand pacing (8-20s) to spread bursty traffic out.
#  v14.21 Color extraction fallback pass for Tree (extract_color_tree) and longest-
#         match scan for Cizaro (extract_color_cizaro) — see COLOR_FROM_TITLE_BRANDS
#         block below for full detail and tested accuracy figures.
#  v14.22 TWO FIXES — see full rationale inline at each change site:
#
#         FIX 1 — LCW color-level is_in_stock corruption (size backfill was
#         overwriting the wrong field). Diagnosed live via Supabase: 562 LCW
#         stockout_events, 100% with size=NULL, several SKUs showing 3-5
#         consecutive "restock" events with ZERO "stockout" events between them
#         (e.g. lcw_5048758: restock@06-08, restock@06-11, restock@06-11 again).
#         Root cause confirmed by inspecting the affected rows directly: the
#         color-level parent row (lcw_{opt_id}) was being written TWICE by two
#         different passes that disagree about what is_in_stock means for that
#         row —
#           (a) the catalog pass sets is_in_stock = (AvailableStock > 0), the
#               correct COLOR-WIDE aggregate ("is any size of this color
#               purchasable"), but
#           (b) the size-backfill pass's `i == 0` branch was ALSO writing
#               is_in_stock to that same parent row, using ONE size's stock
#               state (whichever size happened to be first in that day's API
#               response — order not guaranteed stable run to run).
#         When the first size in the array was OOS while other sizes of the
#         same color were in stock, pass (b) flipped the parent to False. The
#         NEXT catalog run then saw AvailableStock > 0 (true — other sizes are
#         still available) against a stale False baseline and logged a
#         "restock" that never really happened. This could repeat indefinitely
#         since size order isn't stable, manufacturing the exact multi-restock,
#         zero-stockout pattern found in the data. Confirmed NOT a bug in
#         detect_and_write_stockout() itself — it was faithfully recording
#         whatever the row said; the row was just being corrupted by a second
#         writer with a different idea of what the field meant.
#         FIX: the size-backfill's i==0 branch no longer writes is_in_stock to
#         the parent row at all. is_in_stock on the COLOR-level parent (the bare
#         lcw_{opt_id} row) is now written EXCLUSIVELY by the catalog pass's
#         AvailableStock read — the one source that actually represents "is
#         this color, in any size, purchasable." The size-level CHILD rows
#         (lcw_{opt_id}_{SIZE}) are unaffected by this fix and keep getting
#         their own correct per-size is_in_stock from the sizes[] array, as
#         before — those rows were never part of the bug (each size has its own
#         external_sku, so they were never the same row being double-written).
#         No backfill/repair needed: this only changes future writes. The
#         parent row's is_in_stock will self-correct on its next catalog pass
#         the same way any other stock-state field would.
#
#         FIX 2 — Carina is a women-only brand; the generic normalize_gender()
#         keyword scan was returning "unisex" for 95% of its catalog (1,287 of
#         1,358 products) because Carina's titles/tags don't reliably say
#         "women" even though the brand sells exclusively women's basics and
#         sleepwear. Added a brand-level override: FEMALE_ONLY_BRANDS = {"carina"}.
#         scrape_shopify() now checks this set BEFORE falling back to
#         normalize_gender() for any brand in it — gender is fixed to "women"
#         unconditionally, no keyword scan involved, no chance of a unisex
#         fallback. Every other brand's gender detection is completely
#         unaffected; this is scoped to exactly one brand via the same opt-in
#         set pattern already used for COLOR_FROM_TITLE_BRANDS and
#         ARABIC_COLOR_BRANDS.
#  v14.23 Mobaco and DeFacto both showed 100% in-stock across their entire
#         variant sets (Mobaco: 7,879/7,879; DeFacto: 25,976/25,976) with zero
#         stockout_events ever recorded for either brand. Diagnosed live via
#         Supabase — these are TWO DIFFERENT root causes that happen to look
#         identical on the surface:
#
#         DEFACTO — confirmed NOT a scraper bug, a permanent data ceiling.
#         DeFacto's CombinProductListByProductLongCode API (the only source of
#         per-size data DeFacto exposes) returns StockQuantity as null for
#         every size, every product — this was already known and documented
#         at that function's definition. Per-variant is_in_stock is correctly
#         inherited from the product-level Stock field because there is no
#         finer signal to read; this is the same category of structural blind
#         spot as DeFacto's already-documented catalog-pagination gap. No code
#         change made here — writing speculative logic against a field the
#         API itself always returns empty would not produce real signal.
#
#         MOBACO — a real, fixable scraper bug, now fixed. v14.19 introduced
#         fetch_mobaco_variations() to pull real per-variation price/stock
#         from /products/{id}/variations, matched against the parent
#         product's variations[] list by reconstructing a (attr_name,
#         attr_value) tuple from both sides and comparing them as text.
#         Confirmed live: across all 416 actively-tracked variable products,
#         EVERY variant of EVERY product shared one identical price with no
#         exceptions — the live lookup was matching 0% of the time, silently
#         falling back to the parent's blanket is_in_stock/price every single
#         run, every variant, the exact "blanket flag" problem v14.19 was
#         built to eliminate. Root cause: the parent product's variations[]
#         summary and the dedicated /variations endpoint are not guaranteed to
#         describe an attribute the same way (one can report a human label,
#         the other a taxonomy slug), so a text-based match across the two is
#         not reliable. FIX: match on the variation's own numeric `id` instead
#         — the one field both API responses are guaranteed to agree on,
#         since they describe the exact same WordPress object. Also found
#         (cosmetic, not actively harmful): 2,690 leftover variant rows across
#         517 products from BEFORE the v14.19 rewrite, frozen at their last
#         write the moment the new engine deployed (confirmed via
#         last_updated_at clustering at the exact cutover timestamp) — these
#         are dead rows under a different SKU-naming scheme, not actively
#         being corrupted; no cleanup performed here since cleanup risks
#         deleting history before Mohammed has had a chance to look. Added a
#         one-run diagnostic print (first variable product only) confirming
#         the id-based match rate, so the next real run leaves visible proof
#         this landed — or a clear signal if Mobaco's actual API shape holds
#         a further surprise.
#  v14.24 NEW FEATURE — sub-category attribute extraction (sleeve length for
#         tops, fit/cut for bottoms). Requested by Mohammed: can finer detail
#         (long/short/no sleeves; wide-leg/skinny/regular; chino/jeans/
#         sweatpants) be scraped reliably across brands? Investigated by
#         sampling 10 random products per brand (all 14) plus a full-table
#         regex pass against every actual top-like/bottom-like product
#         (29,733 rows) before writing any extraction code. Findings:
#
#           - Neither attribute lives in one consistent field across brands.
#             Sleeve length is the stronger signal in category_raw for
#             town_team, ravin, mobaco; in the title for everyone else who
#             states it at all (defacto 35%, ravin 43%, lc_waikiki 11%,
#             town_team 17% — all measured post-implementation against the
#             full catalog). Fit/cut is dominantly a TITLE signal everywhere
#             EXCEPT town_team (ONLY in category_raw, e.g. "Men Jeans" vs
#             "Men Pants" — 0% in title) and cizaro (strong in BOTH, but
#             category_raw needed aggressive normalisation first — see below).
#           - 2s_egypt and dott_jeans/mens_club have low coverage for one or
#             both attributes; for 2s_egypt this is partly a genuine source
#             gap (loungewear/basics catalog) and partly something worse —
#             see the guard below.
#
#         IMPLEMENTATION: new module-level TOP_LIKE_CATEGORIES /
#         BOTTOM_LIKE_CATEGORIES gate which category_normalized values each
#         attribute even applies to. Two extractors — extract_sleeve_length()
#         and extract_fit_cut() — each take a brand-specific field-priority
#         order (SLEEVE_LENGTH_CATEGORY_FIRST_BRANDS / FIT_CUT_CATEGORY_FIRST_
#         BRANDS opt-in sets, same pattern as COLOR_FROM_TITLE_BRANDS),
#         checking one field first and falling back to the other, never
#         guessing — both return None when nothing matches, exactly like the
#         existing colour extractors. Cizaro's category_raw needed an
#         aggressive normalisation pass (_normalize_for_fit_match: lowercase,
#         collapse all punctuation/spacing to single spaces) before matching,
#         since the same fit was found written 5+ different ways ("Wide Leg",
#         "wide-leg", "Wide-Leg", "Wideleg", "Wide- leg") — a direct substring
#         match on the raw field would have missed most of these. Results are
#         combined by build_attributes_extracted() — the single entry point
#         every engine calls — into the new products.attributes_extracted
#         JSONB column (migration: add_attributes_extracted_to_products, GIN
#         indexed), e.g. {"sleeve_length": "long sleeve"} or {"fit": "wide
#         leg"}, never both keys on one product since a category is either
#         top-like or bottom-like, never both.
#
#         GUARD — 2s_egypt pajama contamination. Confirmed live: 2,316 of
#         2s_egypt's 3,091 products classified into a bottoms category
#         (jeans/trousers/shorts/leggings/joggers/sweatpants) are actually
#         PAJAMAS — the pre-existing normalize_category() keyword scan
#         catches "jeans" or "sweatpant" used as a FABRIC/STYLE descriptor
#         inside a pajama title (e.g. "بيجامه رجالي جينز" = "men's denim-look
#         pyjama") and misfiles it as a real denim/sweatpants garment. Running
#         fit/cut extraction on these would manufacture a false sub-category
#         on top of an already-wrong base category. Added
#         _is_2s_egypt_pajama_contaminated() — a narrow guard checked only for
#         this one brand, scanning category_raw/name for "pajama"/"بيجام" and
#         returning None (no extraction attempted) when found. This does NOT
#         fix normalize_category() itself, which is the actual root cause and
#         a pre-existing issue affecting category_normalized accuracy more
#         broadly — that's flagged to Mohammed as a separate item, deliberately
#         not bundled into this feature. Effect of the guard: 2s_egypt's false
#         fit hits dropped from 5 to 3 (the 3 remaining are genuine, verified
#         non-pajama trousers with real fit words in the title).
#
#         VALIDATION: tested against all 29,733 real top-like/bottom-like
#         products in the live database (not synthetic examples) before this
#         was considered done. Spot-checked dozens of real hits per brand by
#         hand across every brand — zero observed false positives after the
#         2s_egypt guard. Brands with near-zero coverage for one or both
#         attributes (2s_egypt, dott_jeans, mens_club on sleeve length) were
#         individually confirmed to be genuine source gaps (the catalog text
#         itself doesn't state the attribute), not parsing misses.
#  v14.25 EXTENDED the v14.24 sub-category pattern to five more category
#         groups, after Mohammed asked whether the same concept generalises
#         beyond tops/bottoms: dress length + dress silhouette (dresses),
#         jacket type (jackets/coats), bra/lounge-top style + brief/bottom
#         style (underwear, mutually exclusive — gated by which garment word
#         the title actually contains, never guessed across that boundary),
#         swimwear silhouette (swimwear), and bag type (bags). Same
#         methodology as v14.24: real samples pulled and regex-checked
#         against the live database BEFORE writing extraction code, every
#         vocabulary validated against actual titles, every extractor
#         returns None rather than guessing. Full detail and exact coverage
#         numbers per group are in the block comment directly above the
#         extractor functions (search "ROUND 2"). Also checked and
#         deliberately EXCLUDED: footwear (sneakers/sandals/boots/loafers/
#         heels/slippers) and belts/hats/jewelry — sampled the same way,
#         found mostly Arabic titles with too little recurring English
#         vocabulary to justify a list right now.
#
#         FULL-TABLE COVERAGE (measured against the live 47,972-row products
#         table, 22 Jun 2026, this is the honest ceiling of what title/
#         category TEXT PARSING can do across 14 differently-run catalogs):
#           - 10,698 products (22.3%) get at least one sub-category attribute.
#           - 37,274 products (77.7%) stay null — split roughly into:
#               ~9,063 (19%) are in categories with no extractor at all
#               (uncategorized, loungewear, socks, belts, jewelry, skirts,
#               hats, scarves, jumpsuits, slippers, sportswear, footwear,
#               kaftans, sunglasses) — checked and found too thin to build.
#               ~28,200 (59%) ARE in a category we extract for, but the
#               brand's own title/category text simply doesn't state the
#               attribute for that specific product — an honest gap in the
#               SOURCE, not a bug in the extractor.
#           - Coverage is heavily brand-dependent: cizaro 49%, ravin 53%,
#             esla 49%, defacto 48%, dott_jeans 47% vs. 2s_egypt 0.1% (almost
#             entirely loungewear + Arabic titles, structurally out of reach
#             for this method) and andora/carina/dalydress in the 15-16% band.
#
#         ── FUTURE DIRECTION: NLP / LLM / COMPUTER VISION ──────────────────
#         Getting durably past this ~22% ceiling with MORE regex vocabulary
#         is not the right lever — every group already checked (footwear,
#         accessories) came back thin not because the word list was
#         incomplete, but because the SOURCE TEXT genuinely doesn't contain
#         the attribute in any language-pattern-matchable form (Arabic-only
#         titles with no transliterated English term; bare SKU codes; one-
#         or-two-word titles like "Dress" or "Baggage" with zero descriptive
#         content). Closing that gap needs a fundamentally different
#         technique, not a bigger dictionary. Two independent directions,
#         not mutually exclusive, both deliberately NOT implemented yet:
#
#         1. LLM-BASED TEXT INFERENCE (the more immediately useful one).
#            Send {brand, category_normalized, category_raw, name} for any
#            product where build_attributes_extracted() currently returns
#            {} to a small/cheap model (e.g. a Haiku-class model) with a
#            constrained prompt asking ONLY for the same canonical labels
#            this file already defines (the FIT_CUT_CANONICAL / DRESS_LENGTH_
#            CANONICAL / etc. dicts above are the right place to source the
#            allowed-value list from, so the LLM's output space matches what
#            downstream queries already expect) — and explicitly allow
#            "unknown" as a valid answer so the model doesn't hallucinate an
#            attribute that genuinely isn't stated, mirroring the None-not-a-
#            guess principle this whole file already follows. Arabic titles
#            are the strongest case for this: an LLM can read "بنطلون حريمي
#            رجل واسعه" and correctly infer "wide leg" the way a fluent human
#            would, where a fixed regex dictionary structurally cannot
#            without transliterating every possible Arabic phrasing by hand.
#            Should run as a SEPARATE batch/offline pass against the
#            DATABASE (read attributes_extracted = '{}', call the model,
#            write back), not inline in the scraper's per-run hot path —
#            keeps the scraper's existing reliability/speed/cost profile
#            completely untouched, and makes it trivial to re-run only the
#            still-null rows after improving the prompt, without re-scraping
#            anything. Needs: a budget cap or row-count cap per run (this
#            file's existing SIZE_CAP-style pattern is the right template),
#            and a confidence/"unknown" path so a bad LLM call degrades to
#            None, never to a wrong stored value, exactly like every
#            extractor in this file already does on a regex miss.
#
#         2. COMPUTER VISION ON image_url (the harder, higher-ceiling one).
#            Every product already has an image_url from the catalog API —
#            completely unused for inference today. A vision model (or a
#            cheaper dedicated classifier, if volume ever justifies training
#            one) could in principle determine sleeve length, neckline,
#            length, and silhouette DIRECTLY from the product photo,
#            independent of whether the brand wrote anything descriptive in
#            the title at all — which is exactly the population text-based
#            extraction can never reach (the ~28,200 in-scope-but-unstated
#            rows above). This is meaningfully more expensive per item than
#            text inference (image tokens cost more than a short text prompt,
#            and many products have 1 image but some brands' galleries have
#            several — would need a rule for which image(s) to send) and
#            current image_url values aren't guaranteed stable/non-expiring
#            for every brand, so this needs its own small feasibility check
#            (confirm image URLs are fetchable months after being scraped,
#            confirm cost per call before committing to it at full catalog
#            scale) before it's worth building. Likely the second phase, after
#            text-based LLM inference above has been tried and its own ceiling
#            measured — no need to reach for the more expensive tool first
#            when the cheaper one hasn't been tested yet.
#
#         Neither direction is implemented in this file. This comment exists
#         so the next iteration starts from "here's what was already tried
#         and why," not from zero.
#  v14.29 THREE NEW DATA STREAMS — low-cost additions that deepen the
#         intelligence products without significant egress or storage cost:
#
#         1. BRAND LAUNCH DATE (source_published_at). Shopify's /products.json
#            includes `published_at` — the real date a product went live on
#            the brand's storefront, often months or years before our scraper
#            first saw it. WooCommerce's Store API has `date_created`. LCW
#            and DeFacto's catalog APIs don't expose a launch date, so those
#            stay NULL (honest). This is captured on the existing upsert —
#            zero extra requests. The column reaches backwards in time:
#            even though our price observations start June 2026, a product
#            published in 2024 gives real lifecycle age for launch-to-
#            markdown velocity and product-age cohort analysis.
#
#         2. BEST-SELLER RANK (top 150 per brand per day). Shopify's public
#            /collections/all/products.json?sort_by=best-selling returns
#            products ranked by the brand's own sales data — a DIRECT
#            demand signal that corroborates stockout-inferred demand with
#            an independent measurement. Capped at 150 per brand to keep
#            storage bounded (~10-20 MB steady state). One request per
#            brand per day (16 Shopify brands × 1 request = 16 requests
#            total). Stored in `bestseller_rank` table. Not available for
#            LCW/DeFacto/WooCommerce (no public sort-by-bestselling API).
#            Runs as a post-run pass in __main__.
#
#         3. DAILY FX RATE (USD→EGP). A single number per day from
#            frankfurter.app (free, no API key). Stored in `fx_rate`
#            table. NOT a per-variant USD price — it's a contextual number
#            joined by date to price_events, used to distinguish FX-driven
#            repricing from genuine promotional markdowns. Critical for
#            defending the honest-discount product against "the currency
#            moved" objections. Runs once at the start of each run.
#
#         DB migration: add_published_at_bestseller_rank_fx_rate
#         (adds source_published_at column + two new tables).
#  v14.30 429 diagnostic logging (execute_with_retry). khotwh/ravin/tree have
#         now failed with 429 across 3 consecutive runs, spanning gaps well
#         over 12h — too long for a real traffic-burst rate limit to still be
#         active. This is the same shape of problem LCW needed a residential
#         proxy for: a WAF blocking the GitHub Actions IP/ASN outright, not
#         measuring our request rate. On the first 429 seen per request, we
#         now log Server / CF-RAY / cf-mitigated / Retry-After / X-RateLimit-
#         Reset — Cloudflare's bot-management headers, plus whether the
#         server gave a real wait time at all. Purely diagnostic: no retry
#         timing, backoff, or control flow changed. Next failing run tells us
#         definitively WAF-block vs. genuine rate limit instead of guessing.
#  v14.31 Move off Webshare onto DataImpulse residential proxy (pricing was
#         the reason for the switch) — this touches BOTH consumers of a
#         proxy, not just the new one:
#         • LCW (get_lcw_session): same Egyptian-exit-IP, one-sticky-session-
#           per-run behavior as before, just expressed in DataImpulse's
#           syntax (__cr.eg + ;sessid.<id>) instead of Webshare's "-eg-<id>"
#           sub-user suffix. WEBSHARE_* env vars and the p.webshare.io proxy
#           are gone from the codebase entirely.
#         • Shopify/WooCommerce brands a WAF is blocking by IP/ASN
#           (DATAIMPULSE_PROXY_BRANDS, get_shopify_session): the v14.30 note
#           only had khotwh/ravin/tree confirmed. The actual post-deploy run
#           showed FIVE more Shopify brands now failing outright at the
#           check_domain pre-flight — dalydress, eagle, just_sbr, mlameh,
#           tomato — plus mobaco (WooCommerce), which wasn't failing but had
#           gone much slower: nearly every per-product /variations call was
#           hitting Cloudflare's "challenge" mitigation and needing a retry,
#           the same WAF signature just masked by execute_with_retry usually
#           succeeding on attempt 2. All 9 are now in DATAIMPULSE_PROXY_BRANDS.
#           Every brand NOT in that set (arafa, activ, esla, town_team,
#           mens_club, dott_jeans, carina, andora, cizaro, defacto) is
#           confirmed still working direct in that same run and is untouched.
#         Both session builders fall back to a direct connection (with a
#         warning, not a crash) if DATAIMPULSE credentials aren't set.
#  v14.32 LCW's first post-v14.31 run failed almost entirely — nearly every
#         page after the first hit repeated timeouts / HTTP-2 SETTINGS-frame
#         errors on curl_cffi. Root cause: scrape_lcw primes one
#         requests.Session (loads the category page first for a cookie/WAF
#         token) and reuses it — same cookies, same IP — for the WHOLE run,
#         so DataImpulse's sticky sessid pinned the entire ~50-page crawl to
#         ONE specific residential home IP. That run's assigned peer was
#         evidently a flaky home connection, and because nothing rotated
#         away from it, one bad peer sank the whole run. (Shopify's sessions
#         have no sessid — they get a fresh IP roughly every request, so one
#         bad peer there only ever cost a single request, which is why that
#         group sailed through unaffected.)
#         Added lcw_fetch_page_resilient(): if a page still fails after its
#         normal execute_with_retry attempts on the current session, it
#         rotates to a fresh sticky sessid (a different residential peer)
#         and retries that one page once more before giving up on it. Both
#         call sites in scrape_lcw (the category's first-page fetch and the
#         per-page loop) now go through this wrapper and thread the
#         (possibly rotated) session back through the rest of the run —
#         including the later per-product size-backfill crawl — so a good
#         IP, once found, is kept rather than discarded after one page.
# ═══════════════════════════════════════════════════════

import hashlib
import json
import os
import psycopg2
import random
import re
import sys
import time
import traceback
from curl_cffi import requests
from khabar_db import create_client, CA_BUNDLE
from datetime import datetime, timezone, timedelta, date

sys.stdout.reconfigure(line_buffering=True)

SUPABASE_URL       = os.environ["SUPABASE_URL"]
SUPABASE_KEY       = os.environ["SUPABASE_KEY"]

# v14.37 — EGRESS FIX. Optional direct-Postgres URL, used ONLY for the
# per-brand variant preload. Deliberately os.environ.get() and NOT
# os.environ[...]: if the secret is not wired into a workflow, the preload
# silently falls back to the old PostgREST path and the run behaves exactly
# as before. Safe to deploy, and revertible by unsetting the secret alone.
SUPABASE_DB_URL    = os.environ.get("SUPABASE_DB_URL", "").strip() or None
KHABAR_DB_URL      = os.environ.get("KHABAR_DB_URL", "").strip() or SUPABASE_DB_URL  # single switch: point at PlanetScale (or Supabase-direct to A/B test)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_API       = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"

# =====================================================================
# v14.23 — CHANGE-DETECTION (write-skip) for product_variants.
#
# WHY: the scraper rewrote all ~483K variant rows every run whether or not
# anything changed. In Postgres an UPDATE is a delete+insert, so that churned
# ~2M dead tuples/day, inflating storage toward the 500MB cap between weekly
# VACUUMs and making last_updated_at meaningless (it said "changed today" for
# rows untouched in weeks).
#
# WHAT: before upserting a variant, compare it against the prev_stock_state we
# already loaded (free — no extra read). If is_in_stock, color, size and
# baseline are all unchanged AND the row is not coming back from delisted,
# there is nothing to write but a new timestamp — so skip it.
#
# THE ONE RULE THAT KEEPS THIS SAFE: bias to WRITE on any doubt. A needless
# write costs a few bytes; a wrongly-skipped write could miss a real change.
# So: no prev record -> write. delisted_at set but row is live now -> write
# (clears the known never-cleared-delisted bug). Any field we can't compare
# with confidence -> write. Only a fully-confident match is skipped.
#
# CHANGE_DETECT_LOG_ONLY: when true (default for first deploys), NOTHING is
# skipped — every row still writes exactly as before — but the counts of
# "would-skip vs would-write" are logged, so you can verify against live data
# that skipped rows really are unchanged BEFORE trusting it to skip for real.
# Flip to false via env CHANGE_DETECT_ACTIVE=1 once the logs look right.
# =====================================================================

CHANGE_DETECT_LOG_ONLY = os.environ.get("CHANGE_DETECT_ACTIVE", "").strip() not in ("1", "true", "True")


def variant_needs_write(row, prev):
    """
    True if this variant must be written; False if it's a confident no-op.
    'row' is a batch_variants entry (has _meta_* fields); 'prev' is the
    prev_stock_state entry for the same SKU (or None).

    Biased hard toward True — only returns False on a fully-confident match.

    v14.23a: compares ONLY is_in_stock, first_observed_price, and delisted
    return. Size and colour were deliberately DROPPED from the decision after
    they caused ~100% false-writes on Shopify brands (LCW, which omits the size
    key, skipped 86%; Shopify brands that carry size skipped ~0% — the tell).
    Rationale: a variant essentially IS its size+colour, so those effectively
    never change for a stable SKU; when one genuinely does, the item arrives
    under a new external_sku and is caught by the `prev is None -> write` rule
    below. Comparing them added enormous false-write risk (type/None edge cases
    between the DB-preloaded value and the freshly-scraped string) for
    virtually zero real signal. is_in_stock and baseline are the only fields
    that both change over time AND matter for storage churn / correctness.
    """
    if prev is None:
        return True                                   # never seen -> write
    if prev.get("delisted_at") is not None:
        return True                                   # coming back from delisted -> must clear flag
    # is_in_stock changed?
    if bool(prev.get("is_in_stock")) != bool(row.get("is_in_stock")):
        return True
    # baseline (first_observed_price) changed? compare as float w/ small eps
    pb, rb = prev.get("first_observed_price"), row.get("first_observed_price")
    if (pb is None) != (rb is None):
        return True
    if pb is not None and rb is not None and abs(float(pb) - float(rb)) > 0.001:
        return True
    return False                                      # confident no-op -> skip


def apply_change_detection(batch_variants, prev_stock_state, brand_name):
    """
    Splits batch_variants into (to_write, skipped_ids_by_sku) and logs counts.
    In LOG_ONLY mode returns ALL rows to write (skips nothing) but still logs
    what it WOULD have skipped. Returns (rows_to_upsert, skipped_sku_to_id).

    skipped_sku_to_id lets the caller still attach variant_db_id to skipped
    rows (from prev_stock_state) so stockout detection is unaffected.
    """
    to_write, skipped_sku_to_id = [], {}
    would_skip = 0
    for row in batch_variants:
        prev = prev_stock_state.get(row["external_sku"])
        if variant_needs_write(row, prev):
            to_write.append(row)
        else:
            would_skip += 1
            # carry the known DB id forward for downstream stockout attach
            skipped_sku_to_id[row["external_sku"]] = prev.get("variant_id")
            if CHANGE_DETECT_LOG_ONLY:
                to_write.append(row)          # log-only: don't actually skip
    mode = "LOG-ONLY (nothing skipped)" if CHANGE_DETECT_LOG_ONLY else "ACTIVE"
    print(f"    change-detect [{mode}] {brand_name}: "
          f"{len(batch_variants)} seen, would-skip {would_skip}, "
          f"writing {len(to_write)}")
    return to_write, skipped_sku_to_id


# Minimum true discount (vs first_observed_price) before a user is alerted.
# Keeps alerts genuine and naturally caps alert volume.
MIN_ALERT_DISCOUNT_PCT = 10

def env_str(name, default):
    """
    v14.37 fix: same class of bug as env_int below, for string variables.
    A GitHub Actions repository variable that exists but is left BLANK
    still comes through as "", not omitted — os.environ.get(name, default)
    only falls back to `default` when the variable is completely UNSET.
    Happened live: DATAIMPULSE_HOST was "deleted" via the GitHub UI in a
    way that actually left it present-but-blank, so the code kept building
    a proxy URL with an empty host (http://user:pass@:PORT) instead of
    falling back to gw.dataimpulse.com — producing the exact
    "No host part in the URL" curl error. Treats "unset" and "blank" the
    same way env_int does for integers.
    """
    val = os.environ.get(name, "").strip()
    return val if val else default


# v14.31: DataImpulse residential proxy — replaces Webshare everywhere
# (pricing was the reason for the move). Used for LCW (previously the only
# Webshare consumer) AND for the Shopify/WooCommerce brands a WAF is
# currently blocking by IP/ASN. gw.dataimpulse.com:823 is the standard HTTP
# gateway.
#
# v14.35: DataImpulse support recommended connecting directly to a gateway
# IP (bypassing DNS resolution of gw.dataimpulse.com) for performance.
# Made configurable via DATAIMPULSE_HOST rather than hardcoded, since a
# support-provided IP can be gateway/load-balancer-specific and may need to
# change or be reverted without another code edit. Defaults to the DNS
# name if the variable isn't set OR left blank (see env_str above) — this
# is a no-op unless a real, non-empty value is put in the repo variable.
DATAIMPULSE_USER      = os.environ.get("DATAIMPULSE_PROXY_USERNAME", "")
DATAIMPULSE_PASS      = os.environ.get("DATAIMPULSE_PROXY_PASSWORD", "")
DATAIMPULSE_HOST      = env_str("DATAIMPULSE_HOST", "gw.dataimpulse.com")
DATAIMPULSE_PORT      = 823
# v14.49: Egypt's residential pool periodically congests — proven live
# 2026-08-20, when a plain-curl control through eg:823 took 15.0s for a request
# that runs in ~1s on a good hour. The old hardcoded 10s proxy timeouts killed
# these slow-but-alive peers, skipping every brand (0 products, silent green
# run). Generous + env-tunable so a bad pool hour no longer blanks the run.
PROXY_HTTP_TIMEOUT    = int(os.environ.get("PROXY_HTTP_TIMEOUT") or "60")
DATAIMPULSE_CONFIGURED = bool(DATAIMPULSE_USER and DATAIMPULSE_PASS)

# v14.55: Decodo dedicated ISP — replaces DataImpulse for Shopify/WooCommerce
# only. 3 static IPs (isp.decodo.com:10001-10003), NOT a rotating pool. LCW
# stays on DataImpulse (get_lcw_session, untouched) — it's working fine there.
# DeFacto has no proxy and is untouched.
#
# Why sticky-per-brand instead of DataImpulse-style per-retry rotation: there
# is no big pool to rotate through here — only 3 IPs. Rotating them like a
# residential pool would just mean each of the 3 IPs gets hit by every brand
# in turn, which looks MORE bot-like, not less, and risks all 3 catching a
# block together. Pinning one brand to one IP for its whole lifetime instead
# mimics a small number of consistent return visitors. Assignment uses
# sha256, not Python's hash() — hash() is randomized per process (security
# feature), so brand->IP would silently reshuffle on every run otherwise.
DECODO_USER  = os.environ.get("DECODO_PROXY_USER", "")
DECODO_PASS  = os.environ.get("DECODO_PROXY_PASS", "")
DECODO_HOST  = env_str("DECODO_HOST", "isp.decodo.com")
DECODO_PORTS = [10001, 10002, 10003]
# v14.80: Decodo is DROPPED. Its 3 static ISP IPs returned HTTP 407 (proxy auth
# failure) in the 2026-11-12 run, and a configured-but-dead tier is worse than
# none: the ladder "escalated" onto it, then (with creds missing) silently fell
# back to DIRECT -- re-hitting the exact IP that was already blocked. It now needs
# an explicit DECODO_ENABLED=1 on top of the credentials, so leftover secrets
# cannot bring it back by accident. Everything below (PROXY_TIERS,
# LCW_PROXY_PROVIDERS, the startup banner) keys off this one flag.
DECODO_ENABLED    = env_str("DECODO_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")
DECODO_CONFIGURED = bool(DECODO_USER and DECODO_PASS) and DECODO_ENABLED

# ── v14.39: exit-country is now per-engine, not global ───────────────────────
#
# WHY THIS EXISTS
# LCW's daily run kept failing or half-failing. Root cause was never the code
# and never really DataImpulse: it was the size of Egypt's residential IP pool.
# Egypt has a few thousand usable residential peers across any provider, so
# rotation kept handing us degraded home connections — bare timeouts, HTTP/2
# handshake errors, sometimes DNS failing through the proxy itself.
#
# Tested Jul 18 2026 (lcw_geo_test_v4.py), Egypt vs Turkey against category 9:
#   ItemCount   5472 == 5472
#   PageCount     55 == 55
#   prices      identical on all 12 sampled products, CurrencyCode "EGP"
#   prime time  Turkey 0.9s vs Egypt 2.0s
# lcwaikiki.eg resolves its storefront region from the DOMAIN, not the exit IP
# (the API echoes Region:8 / Country:country_8 for both). Germany and the UK,
# by contrast, are hard-blocked at the edge with a 403, so this is not "any
# country works" — Turkey specifically is treated as domestic by LCW, which
# makes sense for a Turkish company. Turkey's pool is orders of magnitude
# larger and cleaner than Egypt's. Same $1/GB, no cost change.
#
# WHAT MUST NOT CHANGE
# This applies to LC WAIKIKI ONLY. Every Shopify and WooCommerce brand stays
# on "eg" permanently. Shopify Markets resolves currency and price list from
# the visitor's IP, so a non-Egyptian exit could silently return a different
# currency or regional price list. That would be written into
# first_observed_price — the immutable honest-discount baseline — with no
# error and no visible breakage, and would only surface weeks later as
# nonsense discount-depth signals. Losing access is loud; wrong currency is
# silent. That asymmetry is why the guard below refuses to start rather than
# warns.
LCW_PROXY_COUNTRY      = env_str("LCW_PROXY_COUNTRY", "tr")
# v14.52: Egypt's residential pool is too thin to be reliable, so this is now
# tunable. Shopify /products.json returns the store's BASE currency (EGP)
# regardless of exit country — geo-currency only affects the rendered
# storefront, not this JSON endpoint — so a wider pool does NOT corrupt prices
# for the Shopify path. Set the SHOPIFY_PROXY_COUNTRY repo Variable to:
#   "global" (or blank) -> largest all-country pool (most reliable)
#   "eg,sa,ae,tr,..."   -> a comma-list of countries (DataImpulse syntax)
#   "eg"                -> Egypt only (previous behaviour, the default)
# WooCommerce stays on Egypt (see scrape_woocommerce) because Woo geo-currency
# PLUGINS can switch the Store API currency by IP.
SHOPIFY_PROXY_COUNTRY  = (os.environ.get("SHOPIFY_PROXY_COUNTRY") or "eg").strip().lower()

def _shopify_proxy_user():
    """Build the DataImpulse username for the Shopify pool from
    SHOPIFY_PROXY_COUNTRY. 'global'/blank -> no country suffix (all-country
    pool). A single code or a comma-list -> __cr.<value>."""
    c = SHOPIFY_PROXY_COUNTRY
    if c in ("", "global", "any", "all", "world"):
        return DATAIMPULSE_USER
    return f"{DATAIMPULSE_USER}__cr.{c}"

# ── v14.41: force HTTP/1.1 on LCW proxy sessions ─────────────────────────────
#
# The Jul 18 Turkey run failed ~50% of pages with two errors, repeatedly:
#   curl (16) "Remote peer returned unexpected data while we expected SETTINGS
#             frame. Perhaps, peer does not support HTTP/2 properly."
#   curl (28) bare timeout, zero bytes ever received
#
# A SETTINGS frame is the opening handshake of an HTTP/2 connection. Failing
# there means the connection broke before any HTTP request was even sent — so
# this is the proxy gateway, not LC Waikiki. Two facts confirm it: the prime
# request (a plain page load through the same proxy) succeeded every single
# time at 1705 KB, and the identical requests through the identical Turkish
# DataImpulse pool ran flawlessly from a residential connection in Egypt
# (lcw_geo_test_v4, 0.8s). The only variable that changed is the origin —
# GitHub Actions' Azure range — which points at gw.dataimpulse.com degrading
# or de-prioritising datacenter-origin HTTP/2 connections.
#
# Forcing HTTP/1.1 sidesteps the h2 handshake entirely.
#
# TRADEOFF, stated honestly: impersonate="chrome124" implies HTTP/2 as part of
# the TLS/ALPN fingerprint, so pinning to 1.1 makes the fingerprint marginally
# less convincing to Akamai. Assessed as low risk because prime requests never
# fail — Akamai is not the thing rejecting us. If 403s ever appear, set
# LCW_FORCE_HTTP1=0 to revert without a code change.
LCW_FORCE_HTTP1 = env_str("LCW_FORCE_HTTP1", "1").strip().lower() not in ("0", "false", "no", "off")

def _lcw_http_version():
    """
    Return the curl_cffi HTTP-version constant to pin LCW requests to, or None
    to leave curl_cffi on its default (HTTP/2). This value is injected PER
    REQUEST inside execute_with_retry (see v14.48 note in get_lcw_session) —
    curl_cffi ignores http_version on the Session constructor, which is why the
    v14.41 attempt to pin it there never took effect.
    """
    if not LCW_FORCE_HTTP1:
        return None
    try:
        from curl_cffi.const import CurlHttpVersion
        return CurlHttpVersion.V1_1
    except Exception as e:
        # Older curl_cffi without CurlHttpVersion — degrade to default (h2)
        # rather than crashing the run.
        print(f"  [LCW] HTTP/1.1 pinning unavailable ({e}); using default.")
        return None

def _proxy_http_version():
    """
    v14.49: HTTP/1.1 pin for DataImpulse *proxy* sessions generally — not just
    LCW. HTTP/2 through gw.dataimpulse.com fails intermittently (curl 28
    connection timeouts / SETTINGS-frame errors); LCW was immunised in v14.48
    but the Shopify/Woo proxy path (get_dataimpulse_session) was left on h2 and
    silently blacked out all 20 proxied brands on 2026-08-18 when the gateway's
    h2 degraded to ~100% failure. This value is injected PER REQUEST inside
    execute_with_retry via session._khabar_http_version. Deliberately NOT gated
    on LCW_FORCE_HTTP1 — the Shopify path must stay pinned regardless of the LCW
    toggle. None-safe on older curl_cffi (degrades to default h2, no crash).
    """
    try:
        from curl_cffi.const import CurlHttpVersion
        return CurlHttpVersion.V1_1
    except Exception as e:
        print(f"  [proxy] HTTP/1.1 pinning unavailable ({e}); using default.")
        return None

# v14.40: LCW_PROXY_COUNTRY accepts a comma-separated LIST ("tr,sa,ae").
# Each new sticky session picks one at random, so the crawl draws from the
# combined residential pool of every listed country instead of one. A bad
# hour in any single pool no longer stalls the run — rotation lands in a
# different country's pool rather than another peer in the same bad one.
# Only add a country here after it passes lcw_geo_test_v5.py: identical
# ItemCount, identical prices, and identical Region/Country/currency echoed
# back by the API. A country serving a different storefront would silently
# poison prices, same failure class as the Shopify currency risk above.
def _parse_country_list(raw):
    out, seen = [], set()
    for part in str(raw).split(","):
        code = part.strip().lower()
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out or ["eg"]

LCW_PROXY_COUNTRIES = _parse_country_list(LCW_PROXY_COUNTRY)

def _assert_proxy_country_separation():
    """
    Fail fast at import time if the LCW/Shopify exit-country separation has
    been broken by a config edit. Cheap to run, and the failure it prevents
    (silent currency contamination of first_observed_price) is unrecoverable
    without re-scraping history that no longer exists.
    """
    if SHOPIFY_PROXY_COUNTRY not in ("eg", "global", "any", "all", "world", ""):
        # v14.52: no longer fatal. Shopify /products.json returns base currency
        # (EGP) regardless of exit country, so a wider pool is safe for Shopify.
        # Just note it so a surprising value is visible in the logs.
        print(f"  ℹ️ SHOPIFY_PROXY_COUNTRY = '{SHOPIFY_PROXY_COUNTRY}' (non-eg pool "
              f"in use for Shopify; Woo stays on eg).")
    lcw_brands = {b["name"] for b in BRANDS if b["engine"] == "lcw_proxy"}
    overlap = lcw_brands & DATAIMPULSE_PROXY_BRANDS
    if overlap:
        raise RuntimeError(
            f"FATAL: {sorted(overlap)} appear in both the lcw_proxy engine and "
            f"DATAIMPULSE_PROXY_BRANDS. A brand cannot use both exit countries."
        )


def env_int(name, default):
    """
    v14.36 fix: os.environ.get(name, default) only falls back to `default`
    when the variable is completely UNSET — a GitHub Actions repository
    variable that exists but is left BLANK still gets passed through as an
    empty string "", not omitted. int("") crashes. This happened live:
    LCW_ROTATION_BUDGET was added as a repo variable but left empty, and
    int(os.environ.get("LCW_ROTATION_BUDGET", "8")) still tried int("")
    because the env var WAS set (to ""), so the "8" default never
    triggered. This helper treats "unset" and "blank" identically.
    """
    val = os.environ.get(name, "").strip()
    return int(val) if val else default

# Brands whose storefronts are currently WAF-blocking the GitHub Actions
# runner IP. UPDATED from the actual post-deploy run log (not just the
# v14.30 diagnostic note): dalydress, eagle, just_sbr, mlameh, tomato — plus
# khotwh/ravin/tree already known from v14.30 — all came back "Domain
# unreachable" (429 at check_domain, before scrape_shopify even starts).
# mobaco (WooCommerce) is included too: it didn't fail outright, but nearly
# every /variations request hit Cloudflare's "challenge" mitigation and had
# to retry, which is the same WAF signature — it was just masked because
# execute_with_retry succeeded on attempt 2 most of the time, at the cost of
# ~1.5-2.5s per product instead of one clean request.
# Edit this set directly as brands recover or new ones get blocked.
DATAIMPULSE_PROXY_BRANDS = {
    "dalydress", "eagle", "just_sbr", "mlameh", "khotwh", "tomato",
    "ravin", "tree", "mobaco", "rojada", "arafa", "tie_house", "premoda", "activ", "esla", "town_team", "mens_club", "dott_jeans", "carina", "andora", "cizaro", "coup"
}

BRANDS = [
    {"name": "lc_waikiki", "domain": "www.lcwaikiki.eg",       "engine": "lcw_proxy"},
    {"name": "dalydress",  "domain": "dalydress.com",            "engine": "shopify"},
    {"name": "arafa",      "domain": "arafastores.com",          "engine": "shopify"},
    {"name": "eagle",      "domain": "eagle.com.eg",             "engine": "shopify"},
    {"name": "tie_house",  "domain": "tie-house.com/",           "engine": "shopify"},
    {"name": "premoda",    "domain": "www.premoda.net/",         "engine": "shopify"},
    {"name": "just_sbr",   "domain": "www.justsbr.com",          "engine": "shopify"},
    {"name": "activ",      "domain": "activ.eg",                 "engine": "shopify"},
    {"name": "mlameh",     "domain": "mlameh.com",               "engine": "shopify"},
    {"name": "khotwh",     "domain": "khotwh.com",               "engine": "shopify"},
    {"name": "tomato",     "domain": "www.tomatostores.com",     "engine": "shopify"},
    {"name": "esla",       "domain": "esla-store.com",           "engine": "shopify"},
    {"name": "town_team",  "domain": "www.townteam.com",         "engine": "shopify"},
    {"name": "ravin",      "domain": "shop.iravin.com",          "engine": "shopify"},
    {"name": "mens_club",  "domain": "mensclubcollection.com",   "engine": "shopify"},
    {"name": "tree",       "domain": "tree-stores.com",          "engine": "shopify"},
    {"name": "dott_jeans", "domain": "dottjeans.com",            "engine": "shopify"},
    {"name": "carina",     "domain": "carina.eg",                "engine": "shopify"},
    {"name": "andora",     "domain": "www.andoraeg.com",         "engine": "shopify"},
    {"name": "cizaro",     "domain": "cizaro.net",               "engine": "shopify"},
    {"name": "zodiac",     "domain": "zodiac-eg.co",             "engine": "shopify"},
    {"name": "or_egypt",   "domain": "or-egypt.com",             "engine": "shopify"},
    {"name": "mobaco",     "domain": "mobaco.com",               "engine": "magento_gql"},
    {"name": "rojada",     "domain": "rojada-egy.com",           "engine": "woocommerce"},
    {"name": "coup",       "domain": "coupeg.com",               "engine": "woocommerce"},
    {"name": "defacto",    "domain": "www.defacto.com.eg",       "engine": "defacto"},
]

# Runs at import. Defined above with BRANDS/DATAIMPULSE_PROXY_BRANDS, called
# here because it reads both.
_assert_proxy_country_separation()

BRAND_DISPLAY = {
    "town_team":  "Town Team",
    "ravin":      "Ravin",
    "mlameh":     "Mlameh",
    "just_sbr":   "Just SBR",
    "activ":      "Activ",
    "khotwh":     "Khotwh",
    "tomato":     "Tomato Stores",
    "mens_club":  "Men's Club",
    "tree":       "Tree",
    "dott_jeans": "Dott Jeans",
    "carina":     "Carina",
    "andora":     "Andora",
    "cizaro":     "Cizaro",
    "dalydress":  "Dalydress",
    "esla":       "Esla",
    "mobaco":     "Mobaco",
    "rojada":     "Rojada",
    "lc_waikiki": "LC Waikiki",
    "defacto":    "DeFacto",
    "arafa":      "Arafa Stores",
    "eagle":      "Eagle",
    "tie_house":  "Tie House",
    "premoda":    "Premoda", 
    "zodiac":     "Zodiac",
    "coup":       "Coup",
    "or-egypt":   "Or Egypt",
}

# v14.22 FIX 2: brands whose ENTIRE catalog is a single gender regardless of
# what normalize_gender()'s keyword scan finds in tags/product_type/title.
# Carina is a women-only basics/sleepwear brand; its product titles don't
# reliably contain a gender keyword, so the generic scan was defaulting 95%
# of its catalog to "unisex" — masking the true gender on a brand where it's
# never actually ambiguous. Membership here is the ONLY thing that activates
# this override, so every other brand's gender detection (including the
# normal "unisex" fallback for genuinely mixed-gender catalogs) is completely
# unaffected. Same opt-in-set pattern as COLOR_FROM_TITLE_BRANDS and
# ARABIC_COLOR_BRANDS below.
FEMALE_ONLY_BRANDS = {"carina", "just_sbr", "mlameh", "rojada"}

# ── Category Taxonomy ─────────────────────────────────────────────────────────
CATEGORY_MAP = {
    "t-shirts":    ["t-shirt", " tee ", " tee,", "تيشيرت", "jersey tee", "jersey t"],
    # v14.65 FIX: sweatshirts/hoodies MUST be checked before "shirts" — "shirt"
    # is a substring of "sweatshirt", so with shirts first every sweatshirt was
    # silently mistagged as a plain shirt. Confirmed live across Mobaco, Rojada
    # and Coup (all three had "Sweatshirt"/"SweatShirts & Hoodie" -> "shirts").
    "sweatshirts": ["sweatshirt", "سويت شيرت"],
    "hoodies":     ["hoodie", "hoody", "هودي"],
    "shirts":      ["shirt", "blouse", "tunic", "تونيك", "قميص", "بلوزة"],
    "polos":       ["polo"],
    "cardigans":   ["cardigan", "كارديجان"],
    "sweaters":    ["sweater", "pullover", "knitwear", "knit", "بلوفر"],
    "bodysuits":   ["bodysuit", "body suit", "بودي"],
    "tank-tops":   ["tank", "sleeveless top", "cami", "spaghetti"],
    "jeans":       ["jean", "denim trouser", "دينيم", "جينز"],
    "trousers":    ["trouser", "pant", "chino", "بنطلون", "slacks"],
    "shorts":      ["short", "شورت"],
    "skirts":      ["skirt", "تنورة", "jupe"],
    "leggings":    ["legging", "تايتس", "tight"],
    "joggers":     ["jogger", "sweatpant", "tracksuit bottom", "jogging"],
    "sweatpants":  ["sweat pant"],
    "jackets":     ["jacket", "puffer", "parka", "windbreaker", "جاكيت"],
    "coats":       ["coat", "overcoat", "معطف"],
    "blazers":     ["blazer", "بليزر"],
    "vests":       ["vest", "gilet", "صدرية"],
    "dresses":     ["dress", "فستان", "maxi dress", "midi dress", "mini dress"],
    "jumpsuits":   ["jumpsuit", "playsuit", "overall", "romper", "جمبسوت"],
    "kaftans":     ["kaftan", "قفطان", "abaya", "عباية", "jalabiya", "جلابية"],
    "sneakers":    ["sneaker", "trainer", "athletic shoe", "سنيكر", "كوتشي"],
    "sandals":     ["sandal", "flip flop", "flip-flop", "صندل"],
    "boots":       ["boot", "بوت"],
    "loafers":     ["loafer", "moccasin", "slip-on", "flat shoe"],
    "heels":       ["heel", "pump", "wedge", "stiletto"],
    "slippers":    ["slipper", "house shoe", "شبشب"],
    "bags":        ["bag", "handbag", "backpack", "tote", "clutch", "شنطة", "حقيبة"],
    "belts":       ["belt", "حزام"],
    "scarves":     ["scarf", "شال", "stole"],
    "hats":        ["hat", "cap", "beanie", "قبعة", "طاقية"],
    "jewelry":     ["jewelry", "jewellery", "necklace", "bracelet", "ring", "earring", "مجوهرات"],
    "watches":     ["watch", "ساعة"],
    "sunglasses":  ["sunglass", "eyewear", "نظارة"],
    "socks":       ["sock", "جوارب", "stocking"],
    "underwear":   ["underwear", "bra", "brief", "boxer", "lingerie", "ملابس داخلية"],
    "swimwear":    ["swimwear", "swimsuit", "bikini", "swim trunk", "مايوه"],
    "loungewear":  ["pyjama", "pajama", "nightwear", "sleepwear", "homewear", "بيجامة"],
    "sportswear":  ["sport", "gym", "athletic", "workout", "training", "active"],
}

CATEGORY_GROUPS = {
    "tops":        ["t-shirts", "shirts", "polos", "sweatshirts", "hoodies", "bodysuits", "tank-tops", "cardigans", "sweaters"],
    "bottoms":     ["jeans", "trousers", "shorts", "skirts", "leggings", "joggers", "sweatpants"],
    "outerwear":   ["jackets", "coats", "blazers", "vests"],
    "dresses":     ["dresses", "jumpsuits", "kaftans"],
    "footwear":    ["sneakers", "sandals", "boots", "loafers", "heels", "slippers"],
    "accessories": ["bags", "belts", "scarves", "hats", "jewelry", "watches", "sunglasses", "socks", "underwear"],
    "swimwear":    ["swimwear"],
    "loungewear":  ["loungewear"],
    "sportswear":  ["sportswear"],
}

# ── DeFacto category config ───────────────────────────────────────────────────
# fx_sb1=2182 is the Egypt portal identifier (constant).
# fx_sb2 identifies the gender category:
#   2427 = Men's  |  2426 = Women's
# Confirmed from browser Network tab on 9 Jun 2026.
DEFACTO_CATEGORIES = [
    {
        "name":   "Men",
        "gender": "men",
        "fx_sb1": "2182",
        "fx_sb2": "2427",
    },
    {
        "name":   "Women",
        "gender": "women",
        "fx_sb1": "2182",
        "fx_sb2": "2426",
    },
]

# ── Arabic colour normalisation (2S Egypt) ────────────────────────────────────
# 2S Egypt's Shopify catalog publishes colour names in Arabic. Every other brand
# stores English, and the playbook's cross-brand colour queries ("what % of black
# bottoms got discounted across brands") only work if colours are normalised to a
# single language. Same rationale as the LCW Turkish→English map: a static dict is
# cheaper and more reliable than a translation API (no rate limits, no cost, no
# surprises), and the palette is finite. Alternate Arabic spellings (e.g. the two
# common forms of alef, أ vs ا) are included so real catalog values match.
ARABIC_COLOR_AR_EN = {
    "أسود": "black", "اسود": "black",
    "أبيض": "white", "ابيض": "white", "اوف وايت": "off-white", "أوف وايت": "off-white",
    "رمادي": "grey", "رصاصي": "grey", "جراي": "grey",
    "أحمر": "red", "احمر": "red",
    "أزرق": "blue", "ازرق": "blue",
    "لبني": "light blue", "سماوي": "sky blue", "بترولي": "petrol",
    "كحلي": "navy", "نيفي": "navy",
    "أخضر": "green", "اخضر": "green", "زيتي": "olive", "زيتوني": "olive",
    "أصفر": "yellow", "اصفر": "yellow",
    "وردي": "pink", "زهري": "pink", "روز": "rose", "بمبي": "pink",
    "بنفسجي": "purple", "موف": "mauve", "موفي": "mauve", "ليلكي": "lilac", "لافندر": "lavender",
    "برتقالي": "orange", "مشمشي": "apricot",
    "بني": "brown", "جملي": "camel", "كاميل": "camel", "عسلي": "tan", "ترابي": "taupe",
    "بيج": "beige",
    "كريمي": "cream", "كريم": "cream",
    "ذهبي": "gold", "جولد": "gold",
    "فضي": "silver", "سيلفر": "silver", "نحاسي": "copper",
    "تركواز": "turquoise", "تيفاني": "teal",
    "خمري": "burgundy", "نبيتي": "burgundy", "عنابي": "burgundy", "بوردو": "burgundy", "ماروني": "maroon",
    "كاكي": "khaki", "خاكي": "khaki",
    "فوشيا": "fuchsia",
    "مرجاني": "coral", "كورال": "coral",
    "نعناعي": "mint", "منت": "mint",
    "ملون": "multicolor", "متعدد الألوان": "multicolor", "مطبوع": "printed", "مشجر": "floral",
}

def normalize_arabic_color(raw):
    """Strip + translate Arabic → English when known. Arabic has no letter case,
    so we match the trimmed value directly; Latin-script fallbacks are lowercased
    for cross-brand consistency. Unknown values pass through untouched so we never
    silently drop a colour we haven't mapped yet — it surfaces in the data and can
    be added to the dict (same self-revealing behaviour as the LCW map)."""
    if not raw:
        return None
    key = str(raw).strip()
    if key in ARABIC_COLOR_AR_EN:
        return ARABIC_COLOR_AR_EN[key]
    return key.lower()

# Brands whose Shopify catalogs publish colour names in Arabic. Membership here
# is the ONLY thing that routes a brand's colours through normalize_arabic_color,
# so enabling another Arabic-catalog brand later is a one-line addition and no
# English-catalog brand is ever touched.
ARABIC_COLOR_BRANDS = {"2s_egypt"}

# ── Network ───────────────────────────────────────────────────────────────────

def get_resilient_session():
    return requests.Session(impersonate="chrome124")

def get_dataimpulse_session():
    """
    v14.31: DataImpulse residential proxy session. Mirrors get_lcw_session()'s
    shape — same __cr.eg Egyptian exit-IP reasoning, since these are Egyptian
    storefronts (LCW uses "-eg-" on Webshare; DataImpulse's equivalent syntax
    is "__cr.eg" appended to the username). Returns None if credentials
    aren't set so the caller can fall back to a direct connection.
    """
    if not DATAIMPULSE_CONFIGURED:
        return None
    # v14.39: pinned to SHOPIFY_PROXY_COUNTRY ("eg"). Do NOT parameterise this
    # — see the exit-country note above DATAIMPULSE_PROXY_BRANDS. Shopify
    # Markets prices by IP; a non-Egyptian exit corrupts first_observed_price
    # silently.
    proxy_user = _shopify_proxy_user()
    # v14.50: optional sticky session. Port 823 rotates the exit IP on EVERY
    # request — on a degraded EG pool that is per-request roulette and produces
    # the uniform curl 35 (abrupt TLS close) seen 2026-08-21, since most random
    # peers are dead. A dedicated port in 10000-20000 binds ONE residential IP
    # for ~30 min (the same mechanism the reliable LCW path uses); one healthy
    # peer then carries the whole brand crawl. Currency-safe — still __cr.eg.
    # This session is built once per brand, so the sticky IP holds across that
    # brand's full pagination. Toggle with DATAIMPULSE_STICKY=1.
    _pool = SHOPIFY_PROXY_COUNTRY if SHOPIFY_PROXY_COUNTRY not in ("", "global", "any", "all", "world") else "global"
    if os.environ.get("DATAIMPULSE_STICKY", "0") == "1":
        port = random.randint(10000, 20000)
        print(f"  [DataImpulse] {_pool} pool — sticky session on port.{port}")
    else:
        port = DATAIMPULSE_PORT
        print(f"  [DataImpulse] {_pool} pool — rotating residential session.")
    proxy_url  = f"http://{proxy_user}:{DATAIMPULSE_PASS}@{DATAIMPULSE_HOST}:{port}"
    # v14.51: REVERTED the v14.49 HTTP/1.1 pin. Forcing http_version=V1_1 on a
    # chrome124-impersonated session rewrites the ALPN to ["http/1.1"] only,
    # which real Chrome never sends — Cloudflare (fronting these Shopify stores)
    # flags the mismatched fingerprint and kills the TLS handshake abruptly
    # (curl 35, SSL_ERROR_SYSCALL). The pin gave no benefit (the original
    # outage was curl 28 pool congestion, not HTTP/2) and only broke the
    # fingerprint. Shopify path stays on pure chrome124 = pre-edit behaviour.
    # LCW keeps its own pin because its origin doesn't fingerprint like CF.
    # v14.52: bump the impersonation fingerprint on the Shopify proxy path only
    # (LCW/DeFacto untouched). chrome124 is >1yr old; Cloudflare — which fronts
    # these stores — abruptly rejects stale TLS fingerprints at the handshake
    # (curl 35, SSL_ERROR_SYSCALL), which matches "worked recently, fails now"
    # if CF tightened. Installed curl_cffi 0.16.1 supports up to chrome150.
    # env-tunable so the next bump needs no code change; blank-safe default.
    # v14.53: make the Shopify proxy session IDENTICAL to the LCW session that
    # works on this same DataImpulse pool. LCW's own log proves the pool + IPs
    # are fine (its pool is literally tr,sa,eg) — the difference was HOW we
    # connect. LCW uses chrome124 + an HTTP/1.1 pin; Shopify had drifted to
    # chrome146 + no pin (my v14.51/v14.52 changes), so it went out as HTTP/2,
    # which is BROKEN through gw.dataimpulse.com (v14.48) and gets killed at the
    # handshake (curl 35). Restoring both matches the known-good LCW path.
    # Fingerprint stays env-tunable but now defaults to chrome124 like LCW.
    # v14.54: PROVEN by the fingerprint-sweep diagnostic — every fingerprint on
    # HTTP/2 (curl_cffi default, NO pin) returned 200 through this proxy to the
    # Cloudflare-fronted Shopify stores. So Shopify must stay on HTTP/2. The
    # HTTP/1.1 pin (needed by LCW, whose gateway path breaks on h2) is what was
    # killing Shopify's TLS handshake to Cloudflare (curl 35). LCW = Akamai +
    # HTTP/1.1; Shopify = Cloudflare + HTTP/2 — they genuinely need opposite
    # settings, which is why matching them to each other kept failing. No pin
    # here. Fingerprint stays env-tunable (all of them pass); default chrome124.
    _imp = os.environ.get("SHOPIFY_IMPERSONATE") or "chrome124"
    session = requests.Session(impersonate=_imp, proxies={"https": proxy_url, "http": proxy_url})
    session._khabar_eg_proxy = True   # v14.51: execute_with_retry rotates the exit peer per retry
    return session

def _decodo_port_for(brand_name):
    h = int(hashlib.sha256(brand_name.encode()).hexdigest(), 16)
    return DECODO_PORTS[h % len(DECODO_PORTS)]

def get_decodo_session(brand_name):
    """One of Decodo's 3 static ISP IPs, deterministically pinned per brand
    (same brand always gets the same IP, stable across runs/restarts)."""
    if not DECODO_CONFIGURED:
        return None
    port = _decodo_port_for(brand_name)
    proxy_url = f"http://{DECODO_USER}:{DECODO_PASS}@{DECODO_HOST}:{port}"
    session = requests.Session(impersonate="chrome124", proxies={"https": proxy_url, "http": proxy_url})
    session._khabar_decodo_port = port
    return session

# v14.57: cascading proxy tier for Shopify/WooCommerce, applied PER BRAND —
# not just the first one. Two layers:
#   - a BASELINE tier (_proxy_tier_state), decided by the first Shopify/Woo
#     brand of the run (the canary). If the canary needs to escalate, that
#     means the runner's IP itself is likely blocked, so the new tier
#     becomes the baseline for every brand after it — no point re-probing
#     "direct" on brand 2 if brand 1 just proved it's blocked run-wide.
#   - a per-brand OVERRIDE (_proxy_tier_override_stack), used by every
#     brand's own escalation attempts. A brand blocked *individually* (its
#     own WAF rule, unrelated to the runner IP) escalates and retries on
#     ITS OWN, without dragging every other brand up to a proxy tier they
#     don't need — that would burn Decodo/DataImpulse bandwidth for brands
#     that were never broken.
# Direct is free — always the starting point unless the baseline has
# already moved. get_shopify_session() just reads _proxy_tier_name(); it
# has no idea whether it's reading the baseline or a brand's own override.
PROXY_TIERS = ["direct", "dataimpulse"] + (["decodo"] if DECODO_CONFIGURED else [])
_proxy_tier_state = {"idx": 0}          # baseline, set by the canary
_proxy_tier_override_stack = []          # per-brand override, if any
_proxy_canary_done = {"done": False}
# v14.7x: partial-scrape escalation. scrape_shopify records the page it died on
# (HTTP 403/429/5xx or a network exception that survived the retry budget);
# the cascade then retries THAT brand on the next tier, resuming from that page.
_shopify_partial = {}   # brand -> page the scrape failed on
_shopify_resume  = {}   # brand -> page the next (escalated) attempt starts at
_shopify_tail    = {}   # brand -> how a CLEAN-looking scrape ended (see _suspect_truncation)

# v14.7x: SILENT-TRUNCATION DETECTOR. The error path above catches a page that
# fails loudly (403/429/exception). It cannot catch a catalogue that simply
# STOPS: an empty 200 page mid-catalogue looks identical to a real end. Two
# independent tells, then a second-route check before anything is believed:
#   1. Shape  -- a real catalogue almost always ends on a PARTIAL page (the
#      remainder). Ending right after a completely full 250-item page happens
#      by chance only ~1 time in 250, so it is suspicious with zero history.
#   2. Size   -- collected far fewer products than the brand's active catalogue
#      (products still is_active, i.e. seen within housekeeping's 14-day
#      window, so a few days of truncation cannot drag the yardstick down).
#      Needs BOTH a relative shortfall and an absolute gap, so a 10-product
#      boutique wobbling by 2 is never flagged.
# A suspicion alone changes nothing. It triggers ONE probe request for the
# page that came back empty, over the next proxy tier up:
#   probe returns products -> the empty page was a block: resume there.
#   probe also empty       -> two routes agree it ends there: genuine change
#                             (e.g. a real clearance), accept it, no extra cost.
#   probe errors           -> try the next tier; if none can answer, say so.
SUSPECT_COVERAGE = float(os.environ.get("SUSPECT_COVERAGE") or "0.85")
SUSPECT_MIN_GAP  = int(os.environ.get("SUSPECT_MIN_GAP") or "50")
SHOPIFY_PAGE_LIMIT = 250

def _suspect_truncation(seen, last_page_len, expected):
    """Pure. Returns a list of human-readable reasons (empty list = looks fine)."""
    reasons = []
    if last_page_len >= SHOPIFY_PAGE_LIMIT:
        reasons.append(f"catalogue ended right after a full {SHOPIFY_PAGE_LIMIT}-product page "
                       f"(a genuine end is almost always a partial page)")
    if expected:
        gap = expected - seen
        if gap >= SUSPECT_MIN_GAP and seen < SUSPECT_COVERAGE * expected:
            reasons.append(f"collected {seen:,} vs ~{expected:,} active products "
                           f"({100.0 * seen / expected:.0f}%, short by {gap:,})")
    return reasons

def _shopify_active_count(supabase, brand_name):
    """Active-catalogue size for the brand, or None if it can't be read."""
    try:
        r = safe_db_execute(
            supabase.table("products").select("id", count="exact")
            .eq("brand", brand_name).eq("is_active", True).limit(1)
        )
        return int(r.count) if (r is not None and r.count is not None) else None
    except Exception:
        return None

def _shopify_probe_page(brand_name, domain, page, tier_idx):
    """ONE request for `page` over proxy tier `tier_idx`.
    Returns ("products", n) | ("empty", 0) | ("error", reason). Never raises."""
    _proxy_tier_override_stack.append(tier_idx)
    try:
        sess = get_shopify_session(brand_name)
        url = f"https://{domain}/products.json?limit={SHOPIFY_PAGE_LIMIT}&page={page}"
        r = execute_with_retry(sess.get, url, max_retries=2, backoff=2,
                               timeout=PROXY_HTTP_TIMEOUT, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return ("error", f"HTTP {r.status_code}")
        try:
            prods = r.json().get("products")
        except Exception:
            return ("error", "non-JSON response")
        if prods is None:
            return ("error", "no 'products' key in response")
        return ("products", len(prods)) if prods else ("empty", 0)
    except Exception as e:
        return ("error", str(e)[:120])
    finally:
        _proxy_tier_override_stack.pop()

def _proxy_tier_idx():
    return _proxy_tier_override_stack[-1] if _proxy_tier_override_stack else _proxy_tier_state["idx"]

def _proxy_tier_name():
    return PROXY_TIERS[_proxy_tier_idx()]

def _next_tier_idx(current_idx, brand_name, reason):
    """Pure — returns the next tier index up, or None if already at the top.
    Does not mutate any state; caller decides where to apply the result."""
    if current_idx >= len(PROXY_TIERS) - 1:
        return None
    new_idx = current_idx + 1
    # v14.80: get_shopify_session() falls back to DIRECT when a tier's credentials
    # are missing. "Escalating" onto such a tier would just re-run the same blocked
    # datacenter IP and burn the retry budget for nothing, so refuse to escalate.
    if PROXY_TIERS[new_idx] == "dataimpulse" and not DATAIMPULSE_CONFIGURED:
        print(f"  ⚠️ [{brand_name}] cannot escalate to 'dataimpulse' — credentials not set ({reason}).")
        return None
    print(f"  ⬆️  [{brand_name}] escalating proxy tier -> '{PROXY_TIERS[new_idx]}' ({reason})")
    return new_idx

def get_shopify_session(brand_name):
    """
    v14.57: reads whichever tier is "current" for this call — either the
    baseline (set by the canary brand) or a per-brand override while that
    brand is escalating on its own. See _run_brand_with_proxy_cascade().
    """
    tier = _proxy_tier_name()
    if tier == "direct":
        return get_resilient_session()
    if tier == "dataimpulse":
        session = get_dataimpulse_session()
        if session:
            print(f"  [{brand_name}] Routing via DataImpulse (tier={tier}).")
            return session
        print(f"  ⚠️ [{brand_name}] DATAIMPULSE credentials not set — falling back to direct.")
        return get_resilient_session()
    # tier == "decodo"
    session = get_decodo_session(brand_name)
    if session:
        print(f"  [{brand_name}] Routing via Decodo ISP (port {session._khabar_decodo_port}).")
        return session
    print(f"  ⚠️ [{brand_name}] DECODO credentials not set — falling back to direct.")
    return get_resilient_session()

# v14.60: LCW provider escalation — see get_lcw_session() docstring for the
# full reasoning. Separate from the Shopify/Woo PROXY_TIERS state above:
# LCW is a single brand with its own circuit breaker already, so this only
# needs two providers and no per-brand override stack.
LCW_PROXY_PROVIDERS = ["dataimpulse"] + (["decodo"] if DECODO_CONFIGURED else [])
_lcw_provider_state = {"idx": 0}
# v14.62: set True when scrape_lcw hits the "day already fully checkpointed,
# nothing to do" no-op path (see set-site below). 0 products in THAT case is
# correct-by-design, not a failure — the empty-run guard (and failed_brands/
# retry-pass logic) needs to tell the two apart, since a 1-brand LCW run
# legitimately scanning 0 real products now DOES correctly alert (v14.58
# fix), which means a benign checkpoint no-op must NOT be counted as 0, or
# every re-run on an already-complete day falsely pages as a proxy outage.
_lcw_noop_today = {"flag": False}

def _lcw_maybe_escalate_to_decodo(reason):
    """Called when LCW's own DataImpulse circuit breaker trips. Returns True
    if we just escalated to Decodo (caller should reset its failure counters
    and keep going); False if already on Decodo (caller should really abort
    — there's nothing left to fall back to)."""
    if _lcw_provider_state["idx"] >= len(LCW_PROXY_PROVIDERS) - 1:
        return False
    _lcw_provider_state["idx"] += 1
    print(f"  ⬆️  [LCW] DataImpulse circuit breaker tripped ({reason}) — "
          f"escalating to Decodo for the rest of this run.")
    return True

def get_lcw_session(avoid_country=None):
    """
    v14.34: switched from username-parameter stickiness (__cr.eg;sessid.N on
    the shared gateway port 823) to DataImpulse's primary documented sticky
    method: a dedicated port in the 10000-20000 range, each bound to one
    residential IP for up to ~30 min. Reasoning: the sessid-on-823 approach
    is a secondary/legacy path on their gateway, and the "CONNECT tunnel
    failed, response 502" errors seen in the July 9 run are DataImpulse's
    own tunnel breaking (not Akamai) — a symptom of that shared gateway
    port, not of the target site. Port-based stickiness is their
    first-class mechanism and should be more stable.

    v14.40: country is drawn per-session from LCW_PROXY_COUNTRIES. When
    rotating after a failure, the caller passes the country that just failed
    as `avoid_country` so the replacement session prefers a DIFFERENT
    country's pool — if a whole pool is having a bad hour, retrying inside it
    is the least useful thing we can do. Falls back to the full list when
    only one country is configured.

    v14.60: if DataImpulse's OWN circuit breaker trips this run (see
    _lcw_maybe_escalate_to_decodo, called from scrape_lcw), every session
    request from that point on returns a Decodo session instead — confirmed
    live on 2026-09 that a DataImpulse-wide outage produces identical
    connection-timeout hangs across every country AND across fresh sessions,
    so rotating countries/sessions within DataImpulse gains nothing once
    that's happening. This is a same-run stopgap only: state resets every
    process run, so the NEXT scheduled run always tries DataImpulse first
    again — it isn't a permanent switch, in case DataImpulse recovers.
    Known tradeoff, accepted deliberately: Decodo's 3 static IPs are shared
    with the Shopify/Woo cascade, so LCW landing here shares fate with
    whichever Shopify brand(s) hash to the same IP.
    """
    if _lcw_provider_state["idx"] == 1:
        session = get_decodo_session("lc_waikiki")
        if session:
            session._khabar_http_version = _lcw_http_version()
            print(f"  [LCW] Proxy session selected: provider=decodo port.{session._khabar_decodo_port}")
            return session, "decodo"
        print("  ⚠️ [LCW] Escalated to Decodo but credentials aren't set — "
              "falling back to DataImpulse anyway (will likely keep failing).")
    if not DATAIMPULSE_CONFIGURED:
        return requests.Session(impersonate="chrome124"), None
    choices = [c for c in LCW_PROXY_COUNTRIES if c != avoid_country] or LCW_PROXY_COUNTRIES
    country = random.choice(choices)
    sticky_port = random.randint(10000, 20000)
    proxy_user = f"{DATAIMPULSE_USER}__cr.{country}"
    proxy_url  = f"http://{proxy_user}:{DATAIMPULSE_PASS}@{DATAIMPULSE_HOST}:{sticky_port}"
    print(f"  [LCW] Proxy session selected: country={country} port.{sticky_port}")
    session = requests.Session(impersonate="chrome124",
                               proxies={"https": proxy_url, "http": proxy_url})
    # v14.48: HTTP/1.1 pin, corrected. curl_cffi's Session.__init__ does NOT
    # accept http_version — only the per-request Session.request()/.get()/.post()
    # do. The old code passed http_version to the CONSTRUCTOR (via
    # **_lcw_session_kwargs()), where curl_cffi silently ignored it, so every
    # LCW request since v14.41 (Jul 18) still went out as HTTP/2 and kept
    # failing with curl (16) SETTINGS-frame errors. We now stash the intended
    # http_version ON the session and inject it per-request inside
    # execute_with_retry, which is the one path every LCW call goes through
    # (prime, catalog crawl, size pass). None-safe: if pinning is disabled or
    # unavailable the value is None and nothing is injected (default h2).
    session._khabar_http_version = _lcw_http_version()
    return session, country

def execute_with_retry(session_method, url, max_retries=5, backoff=2, max_delay=60, **kwargs):
    """
    v14.20: widened from the original 3-attempt / 1-2-4s backoff.

    WHY: a real-world run showed Carina, 2S Egypt, Andora, Cizaro (all
    consecutive in BRANDS) and Mobaco all failing with 503/429 in the SAME
    run. Different domains, different platforms (Shopify + WooCommerce) —
    the only common factor is the GitHub Actions runner's IP. This is
    rate-limiting / a transient WAF response triggered by a burst of
    automated traffic from one IP hitting several storefronts back-to-back,
    not five independent site outages. The fix is to absorb a longer
    rate-limit window with patience rather than retry-and-give-up in ~3s.

    CHANGES:
      - max_retries 3 -> 5, backoff base 1 -> 2 (2,4,8,16,32, each capped at
        max_delay=60s) — gives a transient block roughly a minute of total
        retry window to clear before this one request gives up.
      - Random jitter (±30%) added to every delay. Without jitter, a brand
        that fails at the same script-relative moment every run (because the
        run itself is on a fixed schedule) retries on the same fixed
        cadence every time — jitter spreads retries out so they don't
        re-collide with whatever caused the block in the first place.
      - 429 specifically: if the server sends a Retry-After header, honor it
        (capped at max_delay) instead of our own backoff guess — the server
        is telling us exactly how long it wants us to wait.
      - Caller can still override max_retries/backoff per-call. See
        scrape_woocommerce for the call-site pacing fix that addresses the
        ROOT cause of Mobaco's 429s (too many requests too fast) rather than
        just retrying around it.
    """
    # v14.48: if this is an LCW session carrying a pinned HTTP version, inject
    # it per-request (this is the path curl_cffi actually honors). Applies only
    # to sessions tagged in get_lcw_session — Shopify/Woo sessions have no such
    # attribute, so they are untouched and stay on HTTP/2. Caller-supplied
    # http_version always wins.
    _sess = getattr(session_method, "__self__", None)
    _pinned = getattr(_sess, "_khabar_http_version", None)
    if _pinned is not None and "http_version" not in kwargs:
        kwargs["http_version"] = _pinned
    # v14.51: EG proxy sessions rotate their exit peer per attempt (see loop).
    _eg_proxy = getattr(_sess, "_khabar_eg_proxy", False)

    delay = backoff
    for attempt in range(max_retries):
        if _eg_proxy:
            # v14.51: rotate to a FRESH Egyptian sticky peer on EVERY attempt.
            # Sticky pins one exit IP per session, so without this all retries
            # reuse the same slow/dead peer — the eagle curl-28 (one slow peer,
            # 180/228KB, retried 5x on that same peer) and tie_house curl-60
            # (one peer with a broken cert chain) failures on 2026-08-21. A new
            # port = a new residential IP, so a bad peer is dropped instead of
            # hammered. Per-request proxies override the session's; curl_cffi
            # honors them. Currency-safe — still __cr.eg.
            _p  = random.randint(10000, 20000)
            _u  = _shopify_proxy_user()
            _pu = f"http://{_u}:{DATAIMPULSE_PASS}@{DATAIMPULSE_HOST}:{_p}"
            kwargs["proxies"] = {"https": _pu, "http": _pu}
        retry_after = None
        try:
            res = session_method(url, **kwargs)
            if res.status_code == 403:
                # v14.80: one diagnostic line per request, headers only.
                if attempt == 0:
                    print(f"  🔍 403 on {url} (server={res.headers.get('server')}, "
                          f"cf-mitigated={res.headers.get('cf-mitigated')}, "
                          f"{'proxy peer' if _eg_proxy else 'direct runner IP'})")
                # v14.81: a blocked peer is a per-IP verdict, not a per-site one --
                # the next retry gets a fresh random peer and usually passes (about
                # 1 in 3 residential peers is blocked, so 3 tries all failing hit
                # ~3% of pages; khotwh has ~30 proxied pages, hence ~55% of runs
                # ending partial). Use the whole retry budget, with a short fixed
                # wait (peers are independent, so exponential backoff buys nothing).
                if _eg_proxy and attempt < max_retries - 1:
                    _blk = requests.RequestsError("HTTP 403 (this proxy peer is blocked)")
                    _blk.retry_after = 1.5
                    raise _blk
                return res   # direct runner, or peer retries used up: hand the 403 back
            if res.status_code in (429, 500, 502, 503, 504):
                if res.status_code == 429:
                    try:
                        retry_after = float(res.headers.get("Retry-After", ""))
                    except (TypeError, ValueError):
                        retry_after = None
                    # v14.30: one-time diagnostic on the FIRST 429 for this request.
                    # WHY: khotwh/ravin/tree have now failed with 429 across 3
                    # consecutive runs spanning 12h+ gaps — too long for a real
                    # traffic-burst rate limit to still be active. This is the same
                    # shape of problem LCW needed a residential proxy for: a WAF
                    # blocking the GitHub Actions IP/ASN outright, not measuring
                    # our request rate. Server/CF-RAY/cf-mitigated identify
                    # Cloudflare's bot-management layer; whether Retry-After is
                    # present at all tells us if the server is giving a real wait
                    # time or just refusing. Logged once per request (not per
                    # attempt) so a 5-attempt retry doesn't spam five copies of
                    # the same headers.
                    if attempt == 0:
                        diag = {
                            "Server":            res.headers.get("Server"),
                            "CF-RAY":            res.headers.get("CF-RAY"),
                            "CF-Mitigated":      res.headers.get("cf-mitigated"),
                            "Retry-After":       res.headers.get("Retry-After"),
                            "X-RateLimit-Reset": res.headers.get("X-RateLimit-Reset"),
                        }
                        present = {k: v for k, v in diag.items() if v}
                        print(f"  🔍 429 diagnostic on {url}: "
                              f"{present or '(no identifying headers — likely a bare WAF block, not a timed rate limit)'}")
                err = requests.RequestsError(f"HTTP {res.status_code}")
                err.retry_after = retry_after
                raise err
            return res
        except Exception as e:
            if attempt == max_retries - 1:
                print(f"  ❌ Network failed on {url}: {e}")
                raise e
            wait = min(getattr(e, "retry_after", None) or delay, max_delay)
            jitter = wait * random.uniform(-0.3, 0.3)
            sleep_for = max(0.5, wait + jitter)
            print(f"  ⏳ Retrying {url} in {sleep_for:.1f}s (attempt {attempt+1}/{max_retries}, {e})")
            time.sleep(sleep_for)
            delay *= 2

def safe_db_execute(query, retries=3):
    delay = 2
    for attempt in range(retries):
        try:
            return query.execute()
        except Exception as e:
            if attempt == retries - 1:
                print(f"  ❌ Supabase transaction permanently failed: {e}")
                return None
            print(f"  ⚠️ Supabase connection dropped. Retrying in {delay}s... (Attempt {attempt+1}/{retries})")
            time.sleep(delay)
            delay *= 2

# ── Helpers ───────────────────────────────────────────────────────────────────

def normalize_category(text):
    text = text.lower()
    for category, keywords in CATEGORY_MAP.items():
        if any(kw in text for kw in keywords):
            return category
    return "uncategorized"

def normalize_gender(tags, product_type, title):
    text = f"{' '.join(tags)} {product_type} {title}".lower()
    if any(w in text for w in ["women", "woman", "female", "ladies", "girl", "نسائي"]): return "women"
    if any(w in text for w in ["men", "man", "male", "gents", "رجالي"]): return "men"
    if any(w in text for w in ["kid", "child", "baby", "infant", "أطفال"]): return "kids"
    return "unisex"

def detect_options(variants):
    if not variants: return "option1", "option2"
    opt1_values = [str(v.get("option1", "")).strip() for v in variants if v.get("option1")]
    opt2_values = [str(v.get("option2", "")).strip() for v in variants if v.get("option2")]
    opt3_values = [str(v.get("option3", "")).strip() for v in variants if v.get("option3")]
    u_opt1, u_opt2, u_opt3 = len(set(opt1_values)), len(set(opt2_values)), len(set(opt3_values))
    if len(variants) > 1 and (u_opt1 == 1 or u_opt2 == 0) and u_opt2 <= 1 and u_opt3 == 0:
        if u_opt2 > u_opt1: return "option2", "option1"
        return "option1", ("option2" if opt2_values else None)
    def score_col(values):
        score = 0
        size_flags = {"xs","s","m","l","xl","xxl","3xl","4xl","os","one size","small","medium","large"}
        for val in set(values):
            v_low = val.lower()
            if v_low in size_flags: score += 10
            if v_low.isdigit() and (4 <= int(v_low) <= 56): score += 5
        return score
    scores = {"option1": score_col(opt1_values), "option2": score_col(opt2_values), "option3": score_col(opt3_values)}
    size_key = max(scores, key=scores.get)
    if scores[size_key] > 0:
        remaining = [k for k in ["option1","option2","option3"] if k != size_key and any(v.get(k) for v in variants)]
        return size_key, (remaining[0] if remaining else None)
    if u_opt1 >= u_opt2 and u_opt1 >= u_opt3:
        return "option1", ("option2" if u_opt2 > 0 else "option3" if u_opt3 > 0 else None)
    return "option2", "option1"

def check_domain(session, domain):
    # v14.49: HEAD instead of GET — we only need the status code, not the
    # homepage body. Saves one full homepage download per brand per run off the
    # proxy meter. WAF/Cloudflare blocks score the TLS+IP fingerprint, not the
    # HTTP method, so a real block still surfaces (403/429 -> False). 405/501
    # mean the origin refuses HEAD specifically (not a block) -> reachable.
    try:
        code = execute_with_retry(session.head, f"https://{domain}",
                                  timeout=PROXY_HTTP_TIMEOUT,
                                  headers={"User-Agent": "Mozilla/5.0"}).status_code
        return code in (200, 405, 501)
    except Exception:
        return False

# ── Alerts ────────────────────────────────────────────────────────────────────

def send_telegram(session, chat_id, text):
    if not TELEGRAM_BOT_TOKEN: return
    try:
        execute_with_retry(session.post, f"{TELEGRAM_API}/sendMessage",
                           json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=10)
    except:
        pass

def find_and_alert_users(supabase, session, brand, category, variant_size,
                         current_price, product_name, product_url, variant_baseline):
    if not TELEGRAM_BOT_TOKEN or not variant_baseline or current_price >= variant_baseline:
        return
    # Quality floor (v14.7): only alert on a genuinely meaningful markdown.
    # Prevents trivial 1-2% wobble from spamming users and keeps "deal" honest.
    honest_discount = round(((variant_baseline - current_price) / variant_baseline) * 100)
    if honest_discount < MIN_ALERT_DISCOUNT_PCT:
        return
    matches = safe_db_execute(
        supabase.table("user_sizes")
        .select("user_id, users!inner(telegram_id, conversation_state, price_ceiling)")
        .eq("category", category).eq("size", variant_size)
    )
    if not matches or not matches.data: return
    for row in matches.data:
        user_info = row.get("users")
        if not user_info or user_info.get("conversation_state") != "active": continue
        uid     = user_info["telegram_id"]
        ceiling = user_info.get("price_ceiling")
        if ceiling and current_price > float(ceiling): continue
        brand_check = safe_db_execute(
            supabase.table("user_brands").select("user_id").eq("user_id", uid).eq("brand", brand)
        )
        if not brand_check or not brand_check.data: continue
        alert = (
            f"🔥 <b>Deal Alert — {BRAND_DISPLAY.get(brand, brand)}</b>\n\n"
            f"<b>{product_name}</b>\n"
            f"Size: <b>{variant_size}</b>\n"
            f"Was: <s>{int(variant_baseline)} EGP</s>  →  <b>Now: {int(current_price)} EGP</b>\n"
            f"<b>{honest_discount}% OFF (True Discount)</b>\n\n"
            f"👉 <a href='{product_url}'>Shop now</a>"
        )
        send_telegram(session, uid, alert)

# ── Snapshots ─────────────────────────────────────────────────────────────────

def load_last_prices(supabase, brand_name):
    """
    Returns {product_id: price} for this brand's MOST RECENT snapshot day
    within the last 14 days (today preferred, else the latest prior day).

    CRITICAL (v14.7): this MUST paginate. PostgREST silently caps every
    response at 1000 rows regardless of how many snapshots exist, so the
    baseline must be loaded with a .range() loop, not a single query.

    RESILIENCE (v14.12): this previously looked back only ONE day (today, else
    yesterday). For a once-daily brand (LCW) that meant a single missed run —
    e.g. when GitHub's scheduler skipped the midnight slot — left "yesterday"
    empty, so the next run found no baseline, silently re-seeded the whole
    catalog as first-sighted, and detected zero price changes for that day.
    We now pick the most recent snapshot_date that actually HAS data inside a
    14-day window. One skipped run no longer blinds detection: the next run
    just compares against the last day we do have, which correctly captures
    whatever moved during the gap. Beyond 14 days with no data we return empty
    (silent re-seed) so a long outage can't fire a flood of stale "changes".
    """
    today = date.today()
    floor = str(today - timedelta(days=14))
    latest = safe_db_execute(
        supabase.table("price_snapshots")
        .select("snapshot_date")
        .eq("brand", brand_name)
        .lte("snapshot_date", str(today))
        .gte("snapshot_date", floor)
        .order("snapshot_date", desc=True)
        .limit(1)
    )
    if not latest or not latest.data:
        return {}
    target_date = latest.data[0]["snapshot_date"]
    prices, offset = {}, 0
    while True:
        result = safe_db_execute(
            supabase.table("price_snapshots")
            .select("product_id, price")
            .eq("brand", brand_name)
            .eq("snapshot_date", target_date)
            .range(offset, offset + 999)
        )
        rows = (result.data or []) if result else []
        for row in rows:
            if row.get("product_id"):
                prices[row["product_id"]] = float(row["price"])
        if len(rows) < 1000:
            break
        offset += 1000
    return prices

# NOTE (v14.17): load_products_with_fop() was REMOVED here. It used to issue a
# second full-catalog read of the products table per brand per run just to learn
# which products already had first_observed_price. scrape_brand() now derives that
# set (fop_done_ids) for free from the variant preload it already runs, and passes
# it into each engine. See the v14.17 changelog entry at the top of the file.

def product_repr_price(records):
    """
    The single representative current price for a product = median of its
    variant prices. Detection and snapshot writing BOTH use this exact function
    so that the price stored today equals the baseline read back tomorrow when
    nothing has changed — preventing the per-variant flip-flop that otherwise
    manufactures phantom up/down events for multi-price products. (v14.8)
    """
    prices = sorted(r["_meta_price"] for r in records if r.get("_meta_price"))
    return prices[len(prices) // 2] if prices else None

def product_repr_baseline(records):
    """Representative first_observed_price for a product = median of variant baselines."""
    bases = sorted(r["_meta_baseline"] for r in records if r.get("_meta_baseline"))
    return bases[len(bases) // 2] if bases else None

def build_snapshot_rows(brand_name, product_variant_tracking, today, existing_ids):
    rows = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for db_pid, records in product_variant_tracking.items():
        if not records or db_pid in existing_ids:
            continue
        median_price = product_repr_price(records)
        if median_price is None:
            continue
        vd = records[0]
        rows.append({
            "product_id":       db_pid,
            "variant_id":       None,
            "brand":            brand_name,
            "price":            median_price,
            "compare_at_price": vd.get("_meta_compare"),
            "snapshot_date":    str(today),
            "recorded_at":      now_iso,
        })
        existing_ids.add(db_pid)
    return rows

def sync_snapshot_price(supabase, db_pid, today, price):
    """
    Keep today's snapshot equal to the latest detected price (v14.10).
    Snapshots are written once per product per day (first observation). For
    brands scraped several times a day, a sale that starts AFTER the first run
    leaves the snapshot frozen at the pre-sale price — so every later run of the
    day re-compares the new price against the stale baseline and re-fires the
    same "down" event. Updating the snapshot to the latest price after each real
    change makes the baseline track reality, so the drop is recorded once.

    This is ALSO what makes "the last run of the day = the day's close": whichever
    run touches a product last writes the price the weekly aggregation rolls up.
    """
    safe_db_execute(
        supabase.table("price_snapshots")
        .update({"price": price})
        .eq("product_id", db_pid)
        .eq("snapshot_date", str(today))
    )

def detect_and_write_stockout(supabase, variant_db_id, product_id, brand,
                               size, color, prev_stock, curr_stock, curr_price, baseline):
    if prev_stock == curr_stock: return
    event_type   = "stockout" if (prev_stock and not curr_stock) else "restock"
    discount_pct = round(((baseline - curr_price) / baseline) * 100, 2) if (baseline and curr_price < baseline) else None
    safe_db_execute(supabase.table("stockout_events").insert({
        "variant_id":           variant_db_id,
        "product_id":           product_id,
        "brand":                brand,
        "size":                 size,
        "color":                color,
        "event_type":           event_type,
        "price_at_event":       curr_price,
        "discount_pct_at_event": discount_pct,
        "was_on_discount":      bool(discount_pct),
        # v14.44 FIX: write `witnessed` PROVISIONALLY TRUE at insert time.
        #
        # housekeeping.py Task 7 documents, and depends on, exactly this
        # contract: "The scraper writes `witnessed = true` provisionally on
        # every new event ... this task re-judges every event against that
        # variant's FULL history and demotes the ones that don't hold up."
        # The scraper never actually wrote the column, so every new event
        # landed as NULL — and Task 7's reclassifier only DEMOTES true→false,
        # so NULL rows were never judged and never corrected. They simply
        # accumulated, invisible to every downstream query, because
        # compute_signals.py materialises stock events witnessed-ONLY.
        #
        # Measured 2026-07-23: 4,289 restock and 4,095 stockout rows sitting
        # at NULL — roughly 16% of all transitions silently dropped out of
        # Revealed Demand, Size Demand Map and restock-velocity work.
        #
        # True is the correct provisional value here: this function only runs
        # when prev_stock != curr_stock and the caller has already confirmed a
        # prior observed state exists for this variant, so BOTH endpoints of
        # the transition were directly observed. Sequence-level failures
        # (orphan_restock, duplicate_transition) are not visible from here and
        # remain Task 7's job.
        "witnessed":            True,
        "recorded_at":          datetime.now(timezone.utc).isoformat(),
    }))

# ── Color-from-title extraction (Tree, Cizaro) — v14.19 addition ────────────
#
# CONTEXT: Tree and Cizaro publish each colourway as a SEPARATE Shopify
# product rather than as a variant option (e.g. "Black T-Shirt" and "White
# T-Shirt" are two different products, not one product with a colour
# dropdown). detect_options() correctly finds no colour option for these
# brands because there genuinely isn't one in the Shopify variant structure —
# this was never a parsing bug, it's why color coverage measured 13.2% (Tree)
# and 0% (Cizaro) in the June 2026 data integrity audit. The colour IS
# present, but only in the product TITLE.
#
# TESTED ACCURACY (against 76-79 real titles sampled from live Supabase data,
# 20 Jun 2026, graded by hand against ground truth):
#   Tree:    88.2% exact match, 0% wrong (false colour), 7.9% honest miss
#            (typo or unmapped word -> NULL, same as today), 3.9% partial
#            (got the base colour, missed a modifier word like "dark").
#   Cizaro:  93.4% exact match, 0% wrong (false colour), 3.9% honest miss,
#            2.6% genuinely ambiguous in the source title itself (e.g. a
#            title naming both a body colour and a hardware finish colour
#            with no reliable rule for which is "the" product colour).
# The only failure category that matters — extracting an ACTIVELY WRONG
# colour — is 0% for both brands after two rounds of fixes (excluding
# "denim"/"raw denim"/"ice" as false-positive matches, and guarding against
# metal hardware finishes being mistaken for garment colour on buckle-only
# products). Every other failure mode degrades to NULL — the same honest gap
# that exists today — never to a wrong value.
#
# DESIGN: a brand only runs through this path if it's in
# COLOR_FROM_TITLE_BRANDS. No other brand's colour handling changes at all.
# This keeps the blast radius of this feature to exactly the two brands it
# was built for.

# Canonical colour vocabulary for title extraction. Deliberately reuses
# English colour words that already appear as VALUES in this file's own
# LCW_COLOR_TR_EN and ARABIC_COLOR_AR_EN translation maps, plus common
# English colour words not already covered — so this isn't a third,
# disconnected colour list, it's the same vocabulary the brand already
# trusts for LCW and 2S Egypt.
TITLE_COLOR_WORDS = {
    # multi-word phrases — checked before single words so "Navy Blue" wins
    # over a lone "Blue" match (longest-match-wins via the sort below)
    "off-white", "off white", "light blue", "sky blue", "baby blue",
    "navy blue", "mid blue", "dark blue", "ocean blue", "marine blue",
    "acid blue", "bright mid blue", "powder blue", "midnight navy",
    "light grey", "dark grey", "washed black", "washed grey",
    "vintage blue", "deep vintage blue", "oat beige", "rose gold",
    "mint green", "dark grey", "dark olive", "dark mint", "steel blue",
    "army green",
    # single words
    "black", "white", "grey", "gray", "anthracite", "red", "burgundy",
    "pink", "fuchsia", "coral", "orange", "yellow", "ecru", "beige",
    "brown", "khaki", "green", "olive", "petrol", "turquoise", "blue",
    "navy", "indigo", "purple", "plum", "lilac", "multicolor", "cream",
    "gold", "silver", "copper", "camel", "tan", "taupe", "mauve",
    "lavender", "apricot", "maroon", "mint", "chocolate", "honey",
    "lemon", "rose",
}
# NOTE: "denim", "raw denim", and "ice" are intentionally EXCLUDED from this
# vocabulary. Testing showed these are finish/material names in Cizaro's
# catalog ("Ice Denim ... Buckle"), never real garment colours, and always
# produced a wrong match when included. See extract_color_cizaro() below.
TITLE_COLOR_WORDS_SORTED = sorted(TITLE_COLOR_WORDS, key=len, reverse=True)

# Words that, if found in a title, mean an apparent "colour" match is
# actually describing belt/buckle hardware finish, not the garment — so a
# gold/silver/copper match alone (with nothing else found) should be
# discarded rather than stored as the product's colour.
METAL_FINISHES = {"gold", "silver", "copper"}


def extract_color_tree(name):
    """
    Tree's title pattern, in two passes:

    PASS 1 (original, unchanged): colour is the trailing segment after the
    LAST dash-like separator (-, –, —, |), requiring an EXACT match against
    a known colour phrase. This is what keeps the false-positive rate at 0%
    — a segment that doesn't fully resolve to a recognised colour word falls
    through rather than guessing.

    PASS 2 (v14.21 addition): if Pass 1 finds nothing, scan the WHOLE title
    for the longest matching colour phrase (same technique as
    extract_color_cizaro), since a meaningful share of Tree's catalog puts
    the colour at the start or middle of the title instead of as a clean
    trailing segment ("Men's White Casual Polo Shirt", "Men's Running Shoes
    Black", "Boys' Red Crew Neck Sweatshirt - Cotton Blend - Print").

    TESTED (20 Jun 2026, two independent random samples from live data,
    150 + 60 titles, hand-graded against ground truth): Pass 2 recovered
    color on ~25% of previously-NULL Tree variants with ZERO new false
    positives across both samples — every title that genuinely has no
    colour word still correctly returns None; every risk case from the
    original Pass-1-only testing (brand tag "TREE", "Regular fit", "Print"
    as a texture word) still correctly returns None. The only quality loss
    is occasionally dropping a modifier word ("Steel Blue" -> "blue", "Dark
    Mint" -> "mint") — never a wrong base colour.

    Returns a lowercase colour phrase, or None.
    """
    parts = re.split(r'[-–—|]', name)
    if len(parts) >= 2:
        tail = parts[-1].strip().lower()
        if tail:
            for phrase in TITLE_COLOR_WORDS_SORTED:
                if tail == phrase:
                    return phrase

    # Pass 2: whole-title scan, longest-match-wins, only reached when Pass 1
    # found nothing.
    lower = name.lower()
    for phrase in TITLE_COLOR_WORDS_SORTED:
        if re.search(r'(?<![a-z])' + re.escape(phrase) + r'(?![a-z])', lower):
            return phrase
    return None


def extract_color_cizaro(name):
    """
    Cizaro's title pattern has no reliable separator — the colour phrase can
    appear anywhere (start, middle, end), so we scan the whole lowercased
    title for the longest matching colour phrase, deliberately NOT trusting
    position. Two corrections were required after testing against real data
    to eliminate every false-positive case found:

      1. "denim"/"raw denim"/"ice" are excluded from the vocabulary entirely
         — they're finish/material names in this catalog, never colours.
      2. If the only match found is a metal finish word (gold/silver/copper)
         AND the title contains "buckle", that match is hardware finish, not
         garment colour — we look for any other real colour word instead,
         or return None if there isn't one, rather than storing the
         hardware's finish as the product's colour.

    Returns a lowercase colour phrase, or None.
    """
    lower = name.lower()
    scan_target = re.sub(r'\braw\s+denim\b', ' ', lower)
    scan_target = re.sub(r'\bdenim\b', ' ', scan_target)
    scan_target = re.sub(r'\bice\b', ' ', scan_target)

    found = None
    for phrase in TITLE_COLOR_WORDS_SORTED:
        if re.search(r'(?<![a-z])' + re.escape(phrase) + r'(?![a-z])', scan_target):
            found = phrase
            break

    if found in METAL_FINISHES and "buckle" in lower:
        for phrase in TITLE_COLOR_WORDS_SORTED:
            if phrase in METAL_FINISHES:
                continue
            if re.search(r'(?<![a-z])' + re.escape(phrase) + r'(?![a-z])', scan_target):
                return phrase
        return None  # hardware-only title — no real garment colour to report

    return found


def extract_color_activ(name):
    """
    Activ's title pattern (confirmed live, 100% of catalog): the colour is
    the trailing segment after the LAST " - " separator, and it is in
    ARABIC. Examples:
        "ACTIV MEN'S FLIP FLOP - BLACK"           -> "black"
        "سويت شيرت اكتف بناتي - بني"                -> "بني" (brown)
        "حذاء اكتف اطفالي فاشون - كحلي*ازرق"        -> "كحلي*ازرق" (navy/white two-tone)

    We do NOT try to match against a fixed vocabulary here, because Activ's
    colours are Arabic free-text that the colour dictionary (color_map)
    resolves downstream — the same machine that handles every other brand's
    raw colours. So this extractor's only job is to isolate the trailing
    segment cleanly. The dictionary decides what family it maps to.

    Returns the trailing segment (lowercased, trimmed) or None if there's no
    dash separator or the segment is implausible as a colour (too long/short).
    """
    if " - " not in name:
        return None
    tail = name.rsplit(" - ", 1)[-1].strip().lower()
    # Sanity: a real colour segment is short. Reject anything that's clearly
    # not a colour (a whole sentence, or an empty tail).
    if not tail or len(tail) > 30:
        return None
    return tail


def extract_color_tie_house(name):
    """
    Tie House's title pattern (confirmed via 80-title live sample, 15 Jul
    2026): no dash separator exists anywhere in the catalog — colour is
    virtually always the trailing 1-2 word(s) of the title, after fit/
    fabric/style descriptors, e.g.:
        "Regular Fit Chino Dark Blue"          -> "dark blue"
        "Casual Belt Black"                    -> "black"
        "Regular Fit Melton Short Off White"   -> "off white"
        "Perfume"                              -> None (no colour word)
        "Tie House Gift Card -1000 EGP"        -> None (no colour word)

    PASS 1: does the (lowercased) title END with a known colour phrase?
    Longest phrase wins (checked via TITLE_COLOR_WORDS_SORTED, already
    length-sorted). This mirrors Tree's trailing-segment logic but anchors
    on end-of-string instead of a dash, since Tie House has none. A
    boundary check (preceding char must be a space, or match is the whole
    title) stops partial-word false matches like "...ecream" matching
    "cream".

    PASS 2 (fallback, same technique as extract_color_cizaro): only reached
    when Pass 1 finds nothing — e.g. "White Sneakers with Subtle Black
    Details" ends in "Details", not a colour — so scan the whole title for
    the longest matching colour phrase anywhere. Same metal-finish guard as
    Cizaro applies (a gold/silver/copper match next to "buckle" is hardware
    finish, not garment colour).

    Returns a lowercase colour phrase, or None.
    """
    lower = name.strip().lower()

    for phrase in TITLE_COLOR_WORDS_SORTED:
        if lower.endswith(phrase):
            start = len(lower) - len(phrase)
            if start == 0 or lower[start - 1] in (" ", "-"):
                return phrase

    found = None
    for phrase in TITLE_COLOR_WORDS_SORTED:
        if re.search(r'(?<![a-z])' + re.escape(phrase) + r'(?![a-z])', lower):
            found = phrase
            break

    if found in METAL_FINISHES and "buckle" in lower:
        for phrase in TITLE_COLOR_WORDS_SORTED:
            if phrase in METAL_FINISHES:
                continue
            if re.search(r'(?<![a-z])' + re.escape(phrase) + r'(?![a-z])', lower):
                return phrase
        return None

    return found


# Brand -> extraction function. Membership here is the ONLY thing that
# routes a brand's products through title-based colour extraction, so
# enabling another brand later is a one-line addition and no brand outside
# this dict is ever touched.
COLOR_FROM_TITLE_BRANDS = {
    "tree":       extract_color_tree,
    "cizaro":     extract_color_cizaro,
    "activ":      extract_color_activ,
    "tie_house":  extract_color_tie_house,
}


def extract_color_from_title(brand_name, product_name):
    """
    Single entry point used by scrape_shopify(). Returns a lowercase colour
    string, or None if the brand isn't in COLOR_FROM_TITLE_BRANDS, or if the
    brand's extractor doesn't find a confident match. Never raises — a
    malformed title degrades to None, same as today's honest gap, rather
    than crashing the scrape.
    """
    extractor = COLOR_FROM_TITLE_BRANDS.get(brand_name)
    if not extractor:
        return None
    try:
        return extractor(product_name)
    except Exception:
        return None

# ── Sub-category attribute extraction (sleeve length, bottoms fit/cut) ──────
# v14.24 addition.
#
# CONTEXT: Mohammed asked whether finer sub-category detail (sleeve length on
# tops; fit/cut — wide leg, skinny, baggy, chino vs jeans vs sweatpants — on
# bottoms) could be scraped reliably across brands. Investigated by sampling
# 10 random products per brand (all 14) plus full-table regex checks against
# every top-like and bottom-like product. Findings, confirmed against live
# Supabase data on 22 Jun 2026:
#
#   SLEEVE LENGTH lives in TWO different fields depending on the brand, never
#   both, never neither for the brands where it's stated at all:
#     - category_raw is the strong signal for: town_team (21% of tops; title
#       has 0%), ravin (46% in category vs 21% in title), and to a lesser
#       extent mobaco.
#     - title is the strong signal for: defacto (55%), lc_waikiki (18%),
#       andora, tree, carina.
#     - 2s_egypt, dott_jeans, mens_club: low coverage either way — these
#       catalogs (loungewear, basics) mostly don't state sleeve length at all,
#       which is an honest gap in the SOURCE, not a parsing miss.
#
#   BOTTOMS FIT/CUT is dominantly a TITLE signal almost everywhere (cizaro
#   90%, esla 91%, dott_jeans 87%, defacto 61%, ravin 69%, lc_waikiki 49%),
#   with TWO exceptions where category_raw is the real signal instead:
#     - town_team: fit/cut is ONLY in category_raw (e.g. "Men Jeans" vs
#       "Men Pants" — 16% coverage), 0% in title.
#     - cizaro: ALSO has strong category_raw coverage (178/232, 77%) in
#       addition to title — but category_raw is written extremely
#       inconsistently ("Wide Leg", "wide-leg", "Wide-Leg", "Wideleg", "Wide-
#       leg", "Wide Leg , non denim , trousers" are all the same fit), so it
#       must be aggressively normalised (strip spaces/punctuation, lowercase)
#       before matching a canonical vocabulary — a direct substring match on
#       the raw string would miss most of these variants.
#     - mens_club: category_raw has some signal (e.g. "032 Chino") worth
#       checking first since it's cleaner than mens_club's titles for this.
#
#   2s_egypt is a near-total gap (2/3,091 bottoms) for a DIFFERENT reason than
#   "missing data": its catalog is dominated by pyjamas/loungewear, and several
#   of its "jeans"/"leggings" classified products are actually pyjamas whose
#   title mentions "jeans" only as a FABRIC LOOK descriptor (e.g. "بيجامه
#   رجالي جينز" = men's denim-look pyjama) — normalize_category()'s keyword
#   scan is catching the fabric word, not a real bottoms garment. This is a
#   pre-existing category_normalized accuracy issue, NOT something this
#   feature should paper over by inventing a fit value — flagged to Mohammed
#   separately, left untouched here.
#
# DESIGN: two independent extractors, each gated to the categories where the
# attribute is meaningful (sleeve length only for top-like categories; fit/cut
# only for bottom-like categories), each checking fields in a BRAND-SPECIFIC
# priority order discovered above, falling back to the other field if the
# first is empty. Both return None — never a guess — when nothing matches,
# exactly like the existing colour extractors. Result is stored in the new
# products.attributes_extracted JSONB column as e.g. {"sleeve_length": "long
# sleeve"} or {"fit": "wide leg"}, never both keys at once since a product is
# either top-like or bottom-like, not both.

TOP_LIKE_CATEGORIES    = {"t-shirts", "shirts", "polos", "sweatshirts", "hoodies",
                          "cardigans", "sweaters", "bodysuits", "tank-tops", "blazers"}
BOTTOM_LIKE_CATEGORIES = {"jeans", "trousers", "shorts", "leggings", "joggers", "sweatpants"}

# Sleeve length vocabulary. Multi-word phrases first so "short sleeve" wins
# over a lone "sleeve" — not that "sleeve" alone is in this list, but kept
# consistent with the longest-match-wins pattern used by the colour lists.
SLEEVE_LENGTH_WORDS = [
    "short sleeve", "short-sleeve", "short sleeves", "short-sleeves",
    "long sleeve", "long-sleeve", "long sleeves", "long-sleeves",
    "half sleeve", "half-sleeve", "half sleeves",
    "full sleeve", "full-sleeve", "full sleeves",
    "sleeveless", "elbow sleeve", "elbow-sleeve",
    "3/4 sleeve", "three-quarter sleeve",
]
SLEEVE_LENGTH_WORDS_SORTED = sorted(SLEEVE_LENGTH_WORDS, key=len, reverse=True)

# Canonical sleeve-length labels each raw phrase maps to, so "short-sleeve"
# and "short sleeves" both store as the same value rather than fragmenting
# the signal by punctuation/plural variants.
SLEEVE_LENGTH_CANONICAL = {
    "short sleeve": "short sleeve", "short-sleeve": "short sleeve",
    "short sleeves": "short sleeve", "short-sleeves": "short sleeve",
    "long sleeve": "long sleeve", "long-sleeve": "long sleeve",
    "long sleeves": "long sleeve", "long-sleeves": "long sleeve",
    "half sleeve": "half sleeve", "half-sleeve": "half sleeve",
    "half sleeves": "half sleeve",
    "full sleeve": "long sleeve", "full-sleeve": "long sleeve",
    "full sleeves": "long sleeve",
    "sleeveless": "sleeveless",
    "elbow sleeve": "elbow sleeve", "elbow-sleeve": "elbow sleeve",
    "3/4 sleeve": "three-quarter sleeve", "three-quarter sleeve": "three-quarter sleeve",
}

def _find_sleeve_length(text):
    """Longest-match scan for a sleeve-length phrase in already-lowercased text.
    Returns the canonical label, or None."""
    if not text:
        return None
    lower = text.lower()
    for phrase in SLEEVE_LENGTH_WORDS_SORTED:
        if phrase in lower:
            return SLEEVE_LENGTH_CANONICAL.get(phrase, phrase)
    return None

# Brands where category_raw is the stronger sleeve-length signal — checked
# FIRST for these, with title as fallback. Every other brand checks title
# first, with category_raw as fallback. Confirmed from the live coverage
# numbers in the block comment above.
SLEEVE_LENGTH_CATEGORY_FIRST_BRANDS = {"town_team", "ravin", "mobaco"}

def extract_sleeve_length(brand_name, category_normalized, category_raw, name):
    """
    Returns a canonical sleeve-length string, or None if not a top-like
    category, or if neither field yields a confident match. Never raises.
    """
    if category_normalized not in TOP_LIKE_CATEGORIES:
        return None
    try:
        if brand_name in SLEEVE_LENGTH_CATEGORY_FIRST_BRANDS:
            return _find_sleeve_length(category_raw) or _find_sleeve_length(name)
        return _find_sleeve_length(name) or _find_sleeve_length(category_raw)
    except Exception:
        return None

# Bottoms fit/cut vocabulary. Longest-match-wins ordering via the sort below.
# "mom fit"/"mom jeans" intentionally separate from "regular fit" — a "mom"
# cut is a recognisable, named silhouette in this market's listings, not
# interchangeable with a generic "regular fit" label.
FIT_CUT_WORDS = [
    "extreme wide leg", "super baggy", "loose baggy", "wide leg", "wide-leg",
    "wideleg", "wide tailored", "skinny fit", "slim fit", "slim-fit",
    "regular fit", "relaxed fit", "straight fit", "tapered fit",
    "high waist", "high-waist", "boyfriend", "mom fit", "mom-fit", "momfit",
    "mom jeans", "bootcut", "boot cut", "flare", "flared", "baggy",
    "skinny", "slim", "straight", "tapered", "relaxed", "loose",
    "jogger", "joggers", "cargo", "chino", "chinos", "sweatpants",
    "sweatpant", "curvy fit", "skater",
]
FIT_CUT_WORDS_SORTED = sorted(FIT_CUT_WORDS, key=len, reverse=True)

# Canonical fit/cut labels — collapses spelling/spacing/punctuation variants
# to one stored value. This is required for Cizaro in particular: its
# category_raw has been observed as "Wide Leg", "wide leg", "Wide-Leg",
# "Wideleg", "Wide- leg", and "wide-leg" for the exact same fit.
FIT_CUT_CANONICAL = {
    "extreme wide leg": "wide leg", "wide leg": "wide leg", "wide-leg": "wide leg",
    "wideleg": "wide leg", "wide tailored": "wide leg",
    "super baggy": "baggy", "loose baggy": "baggy", "baggy": "baggy", "loose": "baggy",
    "skinny fit": "skinny", "skinny": "skinny",
    "slim fit": "slim", "slim-fit": "slim", "slim": "slim",
    "regular fit": "regular", "straight fit": "straight", "straight": "straight",
    "relaxed fit": "relaxed", "relaxed": "relaxed",
    "tapered fit": "tapered", "tapered": "tapered",
    "high waist": "high waist", "high-waist": "high waist",
    "boyfriend": "boyfriend",
    "mom fit": "mom fit", "mom-fit": "mom fit", "momfit": "mom fit", "mom jeans": "mom fit",
    "bootcut": "bootcut", "boot cut": "bootcut",
    "flare": "flare", "flared": "flare",
    "jogger": "jogger", "joggers": "jogger",
    "cargo": "cargo",
    "chino": "chino", "chinos": "chino",
    "sweatpants": "sweatpants", "sweatpant": "sweatpants",
    "curvy fit": "curvy fit",
    "skater": "skater",
}

def _normalize_for_fit_match(text):
    """
    Aggressive normalisation before fit/cut matching: lowercase, then collapse
    every run of non-alphanumeric characters (spaces, dashes, commas, multiple
    dashes, etc.) down to a single space. This is what lets "Wide-Leg",
    "Wideleg" — wait, "Wideleg" has no separator at all, so it's listed as its
    own vocabulary entry above rather than relying on normalisation to invent
    a word boundary that isn't there. For every OTHER punctuation/spacing
    variant ("Wide Leg" / "Wide-Leg" / "Wide- leg" / "wide-leg"), collapsing
    separators to single spaces is what makes one canonical phrase match all
    of them.
    """
    if not text:
        return ""
    return re.sub(r'[^a-z0-9]+', ' ', text.lower()).strip()

def _find_fit_cut(text):
    """Longest-match scan for a fit/cut phrase in normalised text. Returns the
    canonical label, or None."""
    normalized = _normalize_for_fit_match(text)
    if not normalized:
        return None
    for phrase in FIT_CUT_WORDS_SORTED:
        phrase_normalized = _normalize_for_fit_match(phrase)
        if phrase_normalized and phrase_normalized in normalized:
            return FIT_CUT_CANONICAL.get(phrase, phrase)
    return None

# Brands where category_raw is the stronger (or, for Cizaro, an additional
# strong) fit/cut signal — checked FIRST for these, with title as fallback.
# Every other brand checks title first. Confirmed from the live coverage
# numbers in the block comment above.
FIT_CUT_CATEGORY_FIRST_BRANDS = {"town_team", "cizaro", "mens_club"}

def _is_2s_egypt_pajama_contaminated(category_raw, name):
    """
    v14.24 guard: confirmed live (22 Jun 2026) that 75% of 2s_egypt's
    products classified into a bottoms category (jeans/trousers/shorts/
    leggings/joggers/sweatpants — 2,316 of 3,091) are actually PAJAMAS. The
    pre-existing normalize_category() keyword scan catches "jeans" or
    "sweatpant" used as a FABRIC/STYLE descriptor inside a pajama title
    (e.g. "بيجامه رجالي جينز" = "men's denim-look pyjama") and misfiles it as
    a real denim/sweatpants garment. Extracting a fit/cut value for these
    would manufacture a false sub-category on top of an already-wrong base
    category. This guard does NOT fix normalize_category() itself (a
    separate, pre-existing issue flagged to Mohammed outside this feature)
    — it only stops THIS feature from compounding that error. Scoped to
    2s_egypt only; no other brand's fit/cut extraction is affected.
    """
    raw_lower = (category_raw or "").lower()
    return "pajama" in raw_lower or "بيجام" in (name or "")

def extract_fit_cut(brand_name, category_normalized, category_raw, name):
    """
    Returns a canonical fit/cut string, or None if not a bottom-like
    category, or if neither field yields a confident match. Never raises.
    """
    if category_normalized not in BOTTOM_LIKE_CATEGORIES:
        return None
    if brand_name == "2s_egypt" and _is_2s_egypt_pajama_contaminated(category_raw, name):
        return None
    try:
        if brand_name in FIT_CUT_CATEGORY_FIRST_BRANDS:
            return _find_fit_cut(category_raw) or _find_fit_cut(name)
        return _find_fit_cut(name) or _find_fit_cut(category_raw)
    except Exception:
        return None

# ── Sub-category attribute extraction, ROUND 2 — v14.25 addition ───────────
# Same generalised pattern as v14.24 (sleeve length / fit-cut), extended to
# five more category groups after Mohammed asked whether the concept scales
# beyond tops/bottoms. Investigated the same way: pulled real samples + ran
# regex coverage checks against the live database BEFORE writing any
# extraction code, for every group. Findings (22 Jun 2026, against the live
# 47,972-row products table):
#
#   DRESSES (1,186 total) — THREE separate, independently-occurring
#   attributes, not one: length (mini/midi/maxi — 252 hits, 21%), silhouette
#   (a-line/bodycon/wrap/shirt dress/fit-and-flare — 170 hits, 14%), and
#   sleeve length (136 hits, 11% — reuses the EXACT same vocabulary already
#   built for tops, since "sleeveless"/"long sleeve" mean the same thing on
#   a dress as on a shirt).
#
#   JACKETS/COATS (1,402 total) — ONE attribute, jacket type/style (puffer,
#   bomber, denim jacket, leather jacket, blazer, parka, trench, quilted,
#   windbreaker, biker — 402 hits in title, 29%; category_raw only adds 45
#   more, title is clearly dominant here, no brand-specific override needed).
#
#   UNDERWEAR (964 total) — split into TWO attributes gated by which garment
#   the product actually is (never both on one product): bra/lounge-top
#   style (push-up, padded, unpadded, wireless, wired, strapless, bralette,
#   seamless) when the title says bra/lingerie-top language, vs brief/panty
#   style (thong, bikini, hipster, brazilian, boxer) when it says
#   panty/knicker/boxer language. Combined coverage 364/964 (38%). Bundling
#   these into one generic "underwear style" field would have produced
#   nonsense — a brief's silhouette and a bra's support style are not the
#   same axis, so they're stored under different keys.
#
#   SWIMWEAR (280 total) — ONE attribute, silhouette (one-piece, bikini,
#   swimsuit, tankini, burkini, board short — 174 hits, 62%, the strongest
#   coverage of any group checked in this round).
#
#   BAGS (1,014 total) — ONE attribute, bag type (shoulder bag, crossbody,
#   tote, backpack, clutch, duffel, wallet, satchel, handbag, sling, messenger
#   — 450 hits, 44%). NOTE: "wallet" is included in this vocabulary because
#   it currently shares the bags base category (a pre-existing
#   category_normalized grouping choice, not something this feature changes)
#   — flagged to Mohammed, not fixed here.
#
#   CHECKED AND DELIBERATELY EXCLUDED — footwear (sneakers/sandals/boots/
#   loafers/heels/slippers, ~307 combined) and belts/hats/jewelry (~1,359
#   combined): sampled the same way, found mostly Arabic titles with little
#   recurring English descriptive vocabulary and/or signal too scattered to
#   justify a vocabulary list right now. Revisit if these brands' English
#   title coverage improves, or if Mohammed has brand-specific knowledge of
#   a pattern that isn't visible from text alone.
#
# DESIGN: identical pattern to v14.24 — category-gated, longest-match-wins,
# canonical-label collapsing, returns None rather than guessing. None of
# these five needed a brand-specific field-priority override the way
# town_team/cizaro/mens_club did for fit-cut — title was the dominant signal
# in every one of these five groups, so each new extractor checks title only
# (category_raw's contribution was consistently small enough not to be worth
# the added complexity of a fallback check, except where noted below).

DRESS_CATEGORIES    = {"dresses"}
JACKET_CATEGORIES   = {"jackets", "coats"}
UNDERWEAR_CATEGORIES = {"underwear"}
SWIMWEAR_CATEGORIES  = {"swimwear"}
BAG_CATEGORIES        = {"bags"}

# -- Dress length --
DRESS_LENGTH_WORDS = ["mini dress", "midi dress", "maxi dress",
                      "knee length", "knee-length", "ankle length", "ankle-length",
                      "mini", "midi", "maxi"]
DRESS_LENGTH_WORDS_SORTED = sorted(DRESS_LENGTH_WORDS, key=len, reverse=True)
DRESS_LENGTH_CANONICAL = {
    "mini dress": "mini", "midi dress": "midi", "maxi dress": "maxi",
    "knee length": "knee-length", "knee-length": "knee-length",
    "ankle length": "ankle-length", "ankle-length": "ankle-length",
    "mini": "mini", "midi": "midi", "maxi": "maxi",
}

def extract_dress_length(category_normalized, name):
    if category_normalized not in DRESS_CATEGORIES or not name:
        return None
    try:
        lower = name.lower()
        for phrase in DRESS_LENGTH_WORDS_SORTED:
            if phrase in lower:
                return DRESS_LENGTH_CANONICAL.get(phrase, phrase)
        return None
    except Exception:
        return None

# -- Dress silhouette --
DRESS_SILHOUETTE_WORDS = ["fit and flare", "fit-and-flare", "fit & flare",
                          "a-line", "a line", "bodycon", "shirt dress",
                          "wrap dress", "shift dress", "slip dress", "bandage"]
DRESS_SILHOUETTE_WORDS_SORTED = sorted(DRESS_SILHOUETTE_WORDS, key=len, reverse=True)
DRESS_SILHOUETTE_CANONICAL = {
    "fit and flare": "fit and flare", "fit-and-flare": "fit and flare",
    "fit & flare": "fit and flare",
    "a-line": "a-line", "a line": "a-line",
    "bodycon": "bodycon", "shirt dress": "shirt dress",
    "wrap dress": "wrap", "shift dress": "shift", "slip dress": "slip",
    "bandage": "bandage",
}

def extract_dress_silhouette(category_normalized, name):
    if category_normalized not in DRESS_CATEGORIES or not name:
        return None
    try:
        lower = name.lower()
        for phrase in DRESS_SILHOUETTE_WORDS_SORTED:
            if phrase in lower:
                return DRESS_SILHOUETTE_CANONICAL.get(phrase, phrase)
        return None
    except Exception:
        return None

# -- Jacket/coat type --
JACKET_TYPE_WORDS = ["denim jacket", "leather jacket", "bomber jacket",
                     "puffer jacket", "biker jacket",
                     "puffer", "bomber", "blazer", "parka", "trench",
                     "quilted", "windbreaker", "biker", "varsity"]
JACKET_TYPE_WORDS_SORTED = sorted(JACKET_TYPE_WORDS, key=len, reverse=True)
JACKET_TYPE_CANONICAL = {
    "denim jacket": "denim", "leather jacket": "leather",
    "bomber jacket": "bomber", "puffer jacket": "puffer", "biker jacket": "biker",
    "puffer": "puffer", "bomber": "bomber", "blazer": "blazer",
    "parka": "parka", "trench": "trench", "quilted": "quilted",
    "windbreaker": "windbreaker", "biker": "biker", "varsity": "varsity",
}

def extract_jacket_type(category_normalized, name):
    if category_normalized not in JACKET_CATEGORIES or not name:
        return None
    try:
        lower = name.lower()
        for phrase in JACKET_TYPE_WORDS_SORTED:
            if phrase in lower:
                return JACKET_TYPE_CANONICAL.get(phrase, phrase)
        return None
    except Exception:
        return None

# -- Underwear: bra/top style vs brief/bottom style — gated by garment word --
UNDERWEAR_TOP_HINTS    = ("bra", "bralette", "lingerie top", "corset", "bustier")
UNDERWEAR_BOTTOM_HINTS = ("panty", "panties", "brief", "knicker", "boxer", "thong")

UNDERWEAR_TOP_STYLE_WORDS = ["push-up", "push up", "padded", "unpadded",
                             "wireless", "wire-free", "wired", "non-wired",
                             "strapless", "seamless", "bralette"]
UNDERWEAR_TOP_STYLE_SORTED = sorted(UNDERWEAR_TOP_STYLE_WORDS, key=len, reverse=True)
UNDERWEAR_TOP_STYLE_CANONICAL = {
    "push-up": "push-up", "push up": "push-up",
    "padded": "padded", "unpadded": "unpadded",
    "wireless": "wireless", "wire-free": "wireless", "wired": "wired",
    "non-wired": "wireless", "strapless": "strapless",
    "seamless": "seamless", "bralette": "bralette",
}

UNDERWEAR_BOTTOM_STYLE_WORDS = ["bikini brief", "boy short", "boyshort",
                                "brazilian", "hipster", "thong", "full coverage",
                                "full brief"]
UNDERWEAR_BOTTOM_STYLE_SORTED = sorted(UNDERWEAR_BOTTOM_STYLE_WORDS, key=len, reverse=True)
UNDERWEAR_BOTTOM_STYLE_CANONICAL = {
    "bikini brief": "bikini", "boy short": "boyshort", "boyshort": "boyshort",
    "brazilian": "brazilian", "hipster": "hipster", "thong": "thong",
    "full coverage": "full brief", "full brief": "full brief",
}

def extract_underwear_style(category_normalized, name):
    """
    Returns ("top_style", value) or ("bottom_style", value) or None — gated
    by which garment-type word the title contains, so a bra's support
    style and a brief's cut are never confused with each other. If the
    title contains neither a top-garment word nor a bottom-garment word
    (e.g. a generic "Lingerie Set"), returns None rather than guessing
    which axis applies.
    """
    if category_normalized not in UNDERWEAR_CATEGORIES or not name:
        return None
    try:
        lower = name.lower()
        is_top    = any(h in lower for h in UNDERWEAR_TOP_HINTS)
        is_bottom = any(h in lower for h in UNDERWEAR_BOTTOM_HINTS)
        if is_top and not is_bottom:
            for phrase in UNDERWEAR_TOP_STYLE_SORTED:
                if phrase in lower:
                    return ("top_style", UNDERWEAR_TOP_STYLE_CANONICAL.get(phrase, phrase))
        elif is_bottom and not is_top:
            for phrase in UNDERWEAR_BOTTOM_STYLE_SORTED:
                if phrase in lower:
                    return ("bottom_style", UNDERWEAR_BOTTOM_STYLE_CANONICAL.get(phrase, phrase))
        return None
    except Exception:
        return None

# -- Swimwear silhouette --
SWIMWEAR_WORDS = ["board short", "one-piece", "one piece", "bikini",
                  "swimsuit", "tankini", "burkini"]
SWIMWEAR_WORDS_SORTED = sorted(SWIMWEAR_WORDS, key=len, reverse=True)
SWIMWEAR_CANONICAL = {
    "board short": "board short",
    "one-piece": "one-piece", "one piece": "one-piece",
    "bikini": "bikini", "swimsuit": "swimsuit",
    "tankini": "tankini", "burkini": "burkini",
}

def extract_swimwear_silhouette(category_normalized, name):
    if category_normalized not in SWIMWEAR_CATEGORIES or not name:
        return None
    try:
        lower = name.lower()
        for phrase in SWIMWEAR_WORDS_SORTED:
            if phrase in lower:
                return SWIMWEAR_CANONICAL.get(phrase, phrase)
        return None
    except Exception:
        return None

# -- Bag type --
BAG_TYPE_WORDS = ["shoulder bag", "crossbody bag", "crossbody", "tote bag",
                  "tote", "backpack", "clutch", "duffel", "wallet",
                  "satchel", "handbag", "sling bag", "sling", "messenger bag",
                  "messenger"]
BAG_TYPE_WORDS_SORTED = sorted(BAG_TYPE_WORDS, key=len, reverse=True)
BAG_TYPE_CANONICAL = {
    "shoulder bag": "shoulder bag", "crossbody bag": "crossbody", "crossbody": "crossbody",
    "tote bag": "tote", "tote": "tote", "backpack": "backpack", "clutch": "clutch",
    "duffel": "duffel", "wallet": "wallet", "satchel": "satchel",
    "handbag": "handbag", "sling bag": "sling", "sling": "sling",
    "messenger bag": "messenger", "messenger": "messenger",
}

def extract_bag_type(category_normalized, name):
    if category_normalized not in BAG_CATEGORIES or not name:
        return None
    try:
        lower = name.lower()
        for phrase in BAG_TYPE_WORDS_SORTED:
            if phrase in lower:
                return BAG_TYPE_CANONICAL.get(phrase, phrase)
        return None
    except Exception:
        return None

def build_attributes_extracted(brand_name, category_normalized, category_raw, name):
    """
    Single entry point used by every engine. Returns a dict suitable for the
    products.attributes_extracted JSONB column. Each key is independently
    optional and never raises; absence of a key means genuinely not stated
    by the source, not a parsing failure. v14.24 added sleeve_length/fit;
    v14.25 adds dress_length/dress_silhouette (dresses), jacket_type
    (jackets/coats), top_style/bottom_style (underwear, mutually exclusive
    per the garment-word gate in extract_underwear_style), swimwear_style,
    and bag_type. A product only ever gets keys relevant to its own
    category_normalized — e.g. a t-shirt never gets a bag_type key.
    """
    attrs = {}

    sleeve = extract_sleeve_length(brand_name, category_normalized, category_raw, name)
    if sleeve:
        attrs["sleeve_length"] = sleeve

    fit = extract_fit_cut(brand_name, category_normalized, category_raw, name)
    if fit:
        attrs["fit"] = fit

    dress_len = extract_dress_length(category_normalized, name)
    if dress_len:
        attrs["dress_length"] = dress_len

    dress_sil = extract_dress_silhouette(category_normalized, name)
    if dress_sil:
        attrs["dress_silhouette"] = dress_sil

    jacket_type = extract_jacket_type(category_normalized, name)
    if jacket_type:
        attrs["jacket_type"] = jacket_type

    underwear_result = extract_underwear_style(category_normalized, name)
    if underwear_result:
        key, value = underwear_result
        attrs[key] = value

    swim = extract_swimwear_silhouette(category_normalized, name)
    if swim:
        attrs["swimwear_style"] = swim

    bag = extract_bag_type(category_normalized, name)
    if bag:
        attrs["bag_type"] = bag

    return attrs

# ── Shopify Scraper ───────────────────────────────────────────────────────────

# v14.81: PAGE RESCUE. execute_with_retry already rotates to a fresh peer on each
# attempt, but a Shopify page was still abandoned (and the brand's whole tail
# dropped) after a single burst of 5. Failures here are independent random peer
# blocks, so patience is the correct fix: after a burst fails, cool off and try
# the page again with fresh peers. Residual failure per page falls from ~3% to
# ~1e-8 if blocks are independent. Proxy sessions only -- on the direct runner a
# 403 is the signal to escalate to the proxy, so it must still return at once.
SHOPIFY_RESCUE_ROUNDS  = int(os.environ.get("SHOPIFY_RESCUE_ROUNDS") or "3")
SHOPIFY_RESCUE_COOLOFF = int(os.environ.get("SHOPIFY_RESCUE_COOLOFF") or "20")
_shopify_partial_reason = {}   # brand -> short cause of the page failure (for the alert)

def _get_shopify_page(session, url, headers):
    rounds = SHOPIFY_RESCUE_ROUNDS if getattr(session, "_khabar_eg_proxy", False) else 1
    res, last_exc = None, None
    for rnd in range(rounds):
        if rnd:
            print(f"  🛟 rescue round {rnd + 1}/{rounds} for {url} after {SHOPIFY_RESCUE_COOLOFF}s cool-off")
            time.sleep(SHOPIFY_RESCUE_COOLOFF)
        try:
            res = execute_with_retry(session.get, url, timeout=PROXY_HTTP_TIMEOUT, headers=headers)
            last_exc = None
        except Exception as e:
            res, last_exc = None, e
            continue
        if res.status_code != 403:
            return res
    if res is not None:
        return res          # every round ended in a 403 -- caller treats it as a failed page
    raise last_exc

def scrape_shopify(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids):
    products_seen, price_changes = 0, 0
    _shopify_partial.pop(brand_name, None)
    _shopify_tail.pop(brand_name, None)
    last_page_len, ended_on_empty = 0, False
    page = _shopify_resume.pop(brand_name, 1)  # v14.7x: resume page after an escalation
    # v14.18: kept on ?page=N (since_id is Admin-API only)
    prev_prices = load_last_prices(supabase, brand_name)
    # v14.17: fop_done_ids is passed in from scrape_brand (derived from the
    # variant preload we already load). The separate load_products_with_fop()
    # full-catalog read per brand per run is gone. The set is still mutated
    # locally as new products get seeded so the same row can't be written twice
    # if it appears on multiple catalog pages.
    existing_snapshot_ids = set()
    _snap_offset = 0
    while True:
        _snap = safe_db_execute(
            supabase.table("price_snapshots").select("product_id")
            .eq("brand", brand_name).eq("snapshot_date", str(today))
            .range(_snap_offset, _snap_offset + 999)
        )
        _rows = (_snap.data or []) if _snap else []
        for r in _rows:
            if r.get("product_id"):
                existing_snapshot_ids.add(r["product_id"])
        if len(_rows) < 1000:
            break
        _snap_offset += 1000
    print(f"  {len(existing_snapshot_ids)} snapshots already exist for today.")

    # v14.18: empty-page retry guard. Shopify's storefront /products.json
    # endpoint occasionally returns a transient empty page mid-catalog, which
    # made the old `if not products: break` conclude the catalog had ended.
    # We now retry the same page once before trusting the empty result.
    # Pagination stays on ?page=N — since_id is an Admin API parameter that
    # the public storefront endpoint silently ignores (causes infinite loop).
    empty_confirm = False
    page_error_short = None  # v14.81: short cause, shown in the partial-run Telegram alert
    page_error = None  # v14.7x: set only on a genuine mid-catalog failure,
    # distinct from a confirmed empty page. Checked live 2026-11-04: andora,
    # khotwh, tomato, esla, town_team, ravin, or_egypt all under-counted in
    # the SAME run, at round multiples of the 250-item page size (3, 4, 6, 8,
    # 8, 5 pages) -- every one of them a DataImpulse-proxied brand. The old
    # `except Exception: break` / `if status != 200: break` on this loop is
    # structurally identical to the DeFacto bug fixed 2026-10-16: a mid-
    # catalog failure (proxy blip, 429, timeout) looks EXACTLY like a clean
    # end-of-catalog, since both just `break` out of the same loop. The
    # brand still printed "✅ N products scanned" afterwards -- success,
    # for a partial scrape. execute_with_retry already retries each request
    # up to 5x with backoff (v14.20) before raising, so this loop isn't
    # under-retrying; it's under-REPORTING. Fix: tell the two cases apart
    # and make a real failure impossible to mistake for a finished catalog.
    while True:
        url = f"https://{domain}/products.json?limit=250&page={page}"
        try:
            response = _get_shopify_page(session, url, {"User-Agent": "Mozilla/5.0"})
        except Exception as e:
            if 0 < last_page_len < SHOPIFY_PAGE_LIMIT:
                print(f"  ℹ️ [{brand_name}] page {page} failed after a short page ({last_page_len}) — "
                      f"treating as end of catalogue (coverage check still applies).")
                ended_on_empty = True
                break
            page_error = f"exception on page {page} after full retry budget: {e}"
            page_error_short = "network error"
            print(f"  🛑 [{brand_name}] PARTIAL SCRAPE — {page_error}")
            break
        if response.status_code != 200:
            # v14.80: the previous page was short, so there is no real next page to be
            # blocked from. Do NOT flag a partial (that escalated dalydress onto the paid
            # proxy every sweep for a page that does not exist). _suspect_truncation's
            # coverage test still runs on this end, so a genuinely short catalogue is caught.
            if 0 < last_page_len < SHOPIFY_PAGE_LIMIT:
                print(f"  ℹ️ [{brand_name}] HTTP {response.status_code} on page {page} after a short "
                      f"page ({last_page_len}) — treating as end of catalogue.")
                ended_on_empty = True
                break
            page_error = f"HTTP {response.status_code} on page {page} after full retry budget"
            page_error_short = f"HTTP {response.status_code}"
            print(f"  🛑 [{brand_name}] PARTIAL SCRAPE — {page_error}")
            break
        products = response.json().get("products", [])
        if not products:
            # v14.18: a single empty page might be transient — retry once
            # before concluding the catalog has ended.
            if not empty_confirm:
                empty_confirm = True
                time.sleep(3)
                continue   # retry same page number
            ended_on_empty = True
            break
        empty_confirm = False
        last_page_len = len(products)   # raw page size, before any filtering

        batch_products = []
        for p in products:
            if not p.get("variants"): continue
            safe_image = p["images"][0]["src"] if p.get("images") else None
            # v14.22 FIX 2: Carina is women-only. Skip the generic keyword scan
            # entirely for brands in FEMALE_ONLY_BRANDS — gender is fixed to
            # "women" unconditionally, so a catalog with no gender keywords in
            # its titles/tags (Carina's actual situation) can never fall
            # through to "unisex". No other brand's gender detection changes.
            if brand_name in FEMALE_ONLY_BRANDS:
                resolved_gender = "women"
            else:
                resolved_gender = normalize_gender(p.get("tags", []), p.get("product_type", ""), p["title"])
            cat_norm = normalize_category(f"{p['title']} {p.get('product_type','')}")
            batch_products.append({
                "brand":               brand_name,
                "external_id":         str(p["id"]),
                "name":                p["title"],
                "category_raw":        p.get("product_type", ""),
                "category_normalized": cat_norm,
                "gender":              resolved_gender,
                "sizes_available":     [],
                "url":                 f"https://{domain}/products/{p['handle']}",
                "image_url":           safe_image,
                "last_seen_at":        datetime.now(timezone.utc).isoformat(),
                "is_active":           True,
                "delisted_at":         None,
                # v14.29: brand's real launch date — Shopify's published_at
                # is the date the product went live on the storefront, often
                # predating our scraper by months/years. Captured for free
                # (already in the /products.json response we download).
                "source_published_at": p.get("published_at"),
                # v14.24+v14.25: sub-category detail (sleeve length/fit for tops
                # and bottoms; dress length/silhouette, jacket type, underwear
                # style, swimwear style, bag type for their respective
                # categories) — see build_attributes_extracted for the full list.
                "attributes_extracted": build_attributes_extracted(
                    brand_name, cat_norm, p.get("product_type", ""), p["title"]
                ),
            })
        if not batch_products:
            break

        product_upsert_rows = []
        for i in range(0, len(batch_products), 100):
            res = safe_db_execute(
                supabase.table("products").upsert(batch_products[i:i+100], on_conflict="brand,external_id")
            )
            if res and res.data: product_upsert_rows.extend(res.data)
        product_id_map = {row["external_id"]: row["id"] for row in product_upsert_rows}
        products_seen += len(batch_products)

        for p in products:
            db_pid = product_id_map.get(str(p["id"]))
            if not db_pid: continue
            # v14.17: skip if this product already has a baseline (membership in
            # fop_done_ids, now passed in). The DB still has the IS NULL guard as
            # a belt-and-braces safety net, but cutting the call is the saving.
            if db_pid in fop_done_ids: continue
                        # v16.0 fix: first_observed_price must be the TRUE minimum price
            # across every variant (size/colour), not whichever variant
            # happened to come first in Shopify's JSON — that was arbitrary
            # (JSON order is not price order) and silently locked in a wrong,
            # usually inflated, permanent baseline for ~13% of products.
            variant_prices = [float(v.get("price") or 0) for v in p.get("variants", [])]
            variant_prices = [pr for pr in variant_prices if pr > 0]
            min_variant_price = min(variant_prices) if variant_prices else None
            if min_variant_price:
                safe_db_execute(
                    supabase.table("products")
                    .update({"first_observed_price": min_variant_price})
                    .eq("id", db_pid)
                    .is_("first_observed_price", "null")
                )
                fop_done_ids.add(db_pid)

        batch_variants, product_variant_tracking = [], {}
        for p in products:
            db_pid = product_id_map.get(str(p["id"]))
            if not db_pid: continue
            size_key, color_key = detect_options(p["variants"])
            product_variant_tracking[db_pid] = []
            for v in p["variants"]:
                size  = (v.get(size_key) or "").strip() or None
                color = (v.get(color_key) or "").strip() if color_key else None
                if size and size.lower() == "default title": size = None
                # v14.15: 2S Egypt (and any future Arabic-catalog brand) stores
                # colours in Arabic — normalise to English so cross-brand colour
                # queries work. No-op for every English-catalog brand.
                if color and brand_name in ARABIC_COLOR_BRANDS:
                    color = normalize_arabic_color(color)
                # v14.19: Tree and Cizaro publish each colourway as a SEPARATE
                # Shopify product rather than a variant option, so color_key
                # is correctly None for these brands (there's no colour option
                # to find) — the colour lives only in the product title. This
                # ONLY fires when no variant-level colour was found, and ONLY
                # for brands in COLOR_FROM_TITLE_BRANDS, so it can never
                # override a real Shopify-variant colour and never touches
                # any other brand's data.
                if not color and brand_name in COLOR_FROM_TITLE_BRANDS:
                    color = extract_color_from_title(brand_name, p.get("title", ""))
                price      = float(v.get("price") or 0)
                compare_at = float(v.get("compare_at_price") or 0) if v.get("compare_at_price") else None
                available  = bool(v.get("available"))
                if price == 0: continue
                sku        = f"{domain}_{v['id']}"
                prev       = prev_stock_state.get(sku)
                v_baseline = float(prev["first_observed_price"]) if (prev and prev.get("first_observed_price")) else price
                batch_variants.append({
                    "product_id": db_pid, "external_sku": sku, "color": color, "size": size,
                    "is_in_stock": available, "first_observed_price": v_baseline,
                    "last_updated_at": datetime.now(timezone.utc).isoformat(),
                    "_meta_price": price, "_meta_compare": compare_at, "_meta_baseline": v_baseline,
                    "_meta_size": size, "_meta_color": color, "_meta_available": available,
                })


        if batch_variants:
            # v14.23: decide which variants actually changed. In log-only mode
            # rows_to_write == batch_variants (nothing skipped) but counts are
            # logged; when ACTIVE, unchanged rows are dropped from the upsert.
            rows_to_write, skipped_sku_to_id = apply_change_detection(
                batch_variants, prev_stock_state, brand_name)
            db_payload = [{**{k: v for k, v in row.items() if not k.startswith("_meta_")},
                           "delisted_at": None} for row in rows_to_write]
            variant_upsert_rows = []
            for i in range(0, len(db_payload), 100):
                res = safe_db_execute(
                    supabase.table("product_variants").upsert(db_payload[i:i+100], on_conflict="external_sku")
                )
                if res and res.data: variant_upsert_rows.extend(res.data)
            sku_to_id = {row["external_sku"]: row["id"] for row in variant_upsert_rows}
            # skipped rows never hit the upsert, so their DB id comes from the
            # preload instead — stockout detection & snapshots stay whole.
            sku_to_id.update({k: v for k, v in skipped_sku_to_id.items() if v is not None})
            for vr in batch_variants:
                vr["variant_db_id"] = sku_to_id.get(vr["external_sku"])
                product_variant_tracking[vr["product_id"]].append(vr)

            snap_rows = build_snapshot_rows(brand_name, product_variant_tracking, today, existing_snapshot_ids)
            if snap_rows:
                safe_db_execute(supabase.table("price_snapshots").insert(snap_rows))

            for db_pid, records in product_variant_tracking.items():
                if not records: continue
                sizes_in_stock = [r["_meta_size"] for r in records if r["_meta_available"] and r["_meta_size"]]
                # Per-variant stockout detection (correct at the variant grain).
                for rec in records:
                    prev_v = prev_stock_state.get(rec["external_sku"])
                    if prev_v:
                        detect_and_write_stockout(
                            supabase, rec["variant_db_id"], db_pid, brand_name,
                            rec["_meta_size"], rec["_meta_color"],
                            prev_v["is_in_stock"], rec["_meta_available"],
                            rec["_meta_price"], rec["_meta_baseline"]
                        )
                # Product-level price detection (v14.8): one representative price per
                # product, compared once. This is what build_snapshot_rows stores, so
                # an unchanged product compares equal and produces no event — ending
                # the per-variant flip-flop that manufactured phantom up/down churn.
                curr_price = product_repr_price(records)
                v_base     = product_repr_baseline(records)
                if curr_price is None:
                    continue
                last_p = prev_prices.get(db_pid)
                if last_p is None:
                    prev_prices[db_pid] = curr_price
                elif abs(last_p - curr_price) > 0.01:
                    direction = "down" if curr_price < last_p else "up"
                    price_changes += 1
                    if direction == "down" and v_base and curr_price < v_base:
                        prod = next((p for p in products
                                     if str(p["id"]) == next((k for k, v in product_id_map.items() if v == db_pid), None)), None)
                        if prod:
                            p_cat = normalize_category(f"{prod['title']} {prod.get('product_type','')}")
                            p_url = f"https://{domain}/products/{prod['handle']}"
                            for sz in set(sizes_in_stock):
                                find_and_alert_users(
                                    supabase, session, brand_name, p_cat,
                                    sz, curr_price, prod["title"], p_url, v_base
                                )
                    honest_disc = round(((v_base - curr_price) / v_base) * 100, 2) if (v_base and curr_price < v_base) else None
                    safe_db_execute(supabase.table("price_events").insert({
                        "product_id":    db_pid, "brand": brand_name,
                        "price_before":  last_p, "price_after": curr_price,
                        "compare_at_price": records[0].get("_meta_compare"),
                        "discount_pct":  honest_disc,
                        "direction":     direction, "sizes_in_stock": sizes_in_stock,
                        "recorded_at":   datetime.now(timezone.utc).isoformat(),
                    }))
                    prev_prices[db_pid] = curr_price
                    sync_snapshot_price(supabase, db_pid, today, curr_price)

        print(f"  Page {page} — {len(batch_products)} products processed.")
        time.sleep(1)
        page += 1
    if ended_on_empty and not page_error and last_page_len:
        _shopify_tail[brand_name] = {
            "last_page_len": last_page_len,
            "next_page": page,                      # the page that came back empty
            "expected": _shopify_active_count(supabase, brand_name),
        }
    if page_error:
        _shopify_partial_reason[brand_name] = page_error_short or "unknown"
        _shopify_partial[brand_name] = page
        print(f"  🛑 [{brand_name}] SCRAPE INCOMPLETE — stopped at page {page} "
              f"({products_seen} products collected before the failure). "
              f"Do not read this run's row count as the full catalogue.")
    return products_seen, price_changes

# ── LC Waikiki Scraper ────────────────────────────────────────────────────────

# v14.44 — set once per process by the LCW field inspector (see scrape_lcw).
# Module-level so the dump prints a single time per run rather than once per
# catalog item.
_LCW_FIELDS_DUMPED = False

# v14.44 — run-level discount tally, used by the sanity check at the end of
# scrape_lcw. Lists rather than ints so the inner catalog loop can increment
# them without a `global` declaration at every touch point.
_LCW_DISCOUNTED_SEEN = [0]
_LCW_ITEMS_SEEN = [0]

LCW_CATEGORIES = [
    {
        "id": 9, "name": "Men", "gender": "men",
        "params": [
            {"PropertyId": 67, "PropertyValueId": [10]},
            {"PropertyId": 63, "PropertyValueId": [57794]},
        ],
    },
    {
        "id": 1, "name": "Women", "gender": "women",
        "params": [
            {"PropertyId": 67, "PropertyValueId": [8]},
        ],
    },
]

LCW_BREADCRUMB_GENDER_MAP = {
    "men": "men", "man": "men", "رجال": "men", "رجالي": "men",
    "women": "women", "woman": "women", "نساء": "women", "نسائي": "women",
    "kids": "kids", "children": "kids", "أطفال": "kids",
}

# LCW colour-swatch image filenames are the Turkish colour name (e.g. /siyah.png),
# which is what we end up storing in product_variants.color. This translation map
# normalises them to the English names every other brand uses. The set is finite
# (LCW publishes a fixed palette) so a static dict is cheaper and more reliable
# than a translation API — no rate limits, no cost, no surprises.
LCW_COLOR_TR_EN = {
    "siyah": "black", "beyaz": "white", "gri": "grey", "antrasit": "anthracite",
    "kirmizi": "red", "bordo": "burgundy", "pembe": "pink", "fusya": "fuchsia",
    "mercan": "coral", "turuncu": "orange", "sari": "yellow", "ekru": "ecru",
    "bej": "beige", "kahve": "brown", "haki": "khaki", "yesil": "green",
    "petrol": "petrol", "turkuaz": "turquoise", "mavi": "blue", "lacivert": "navy",
    "indigo": "indigo", "mor": "purple", "murdum": "plum", "lila": "lilac",
    "cokrenkli": "multicolor",
}

def normalize_lcw_color(raw):
    """Lowercase + strip + translate Turkish → English when known. Leaves
    unknown values untouched so we never silently drop a colour we don't
    recognise — those will surface naturally and can be added to the dict."""
    if not raw:
        return None
    key = str(raw).strip().lower()
    return LCW_COLOR_TR_EN.get(key, key)

def lcw_normalize_category(breadcrumb):
    for level in ["Level3", "Level4", "Level2"]:
        raw = (breadcrumb.get(level) or "").lower().strip()
        if not raw: continue
        for category, keywords in CATEGORY_MAP.items():
            if any(kw in raw for kw in keywords):
                return category
    return "uncategorized"

def lcw_normalize_gender(breadcrumb, fallback_gender):
    level1 = (breadcrumb.get("Level1") or "").lower().strip()
    return LCW_BREADCRUMB_GENDER_MAP.get(level1, fallback_gender)

def parse_lcw_page_data(html):
    """
    Extract structured variant data from an LCW product page.

    v14.27 REWRITE (7 Jul 2026) — schema.org ld+json source
    ---------------------------------------------------------
    Around mid-June 2026 LCW moved cartOperationViewModel out of the page
    HTML. Their own on-page comment states:
        "cartOperationViewModel is now loaded securely via props,
         no longer exposed globally"
    The old regex-based parser silently returned None for every page from
    June 15 onward, which is why size population dropped to 0% overnight
    and never recovered — 13,512 variants touched since June 15, only 1
    got a size populated (a fluke).

    New source: the schema.org Product block delivered as
        <script type="application/ld+json">{ ... }</script>
    LCW cannot remove this without losing Google search visibility, so it
    is a more stable long-term surface than the JS variable was.

    Trade-off vs the old parser:
      GAINED  size name list works again (was 100% broken since June 15)
      LOST    per-size stock (schema.org exposes ONE overall availability)
      LOST    per-size price (schema.org exposes ONE price for the model)
      LOST    Options[] enumeration of other colors (the catalog pass
              already enumerates colors upstream, so this loss is
              defensive-only — no downstream signal depended on it)

    Downstream effect: for LCW specifically, all sizes within one color
    will share the same is_in_stock (inherited from the color-level flag
    the catalog pass writes). Signals that depend on per-size stock
    variation (Size Asymmetry, Size Demand Map) become less informative
    for LCW while remaining unaffected for other brands. This is a known
    and documented LCW-specific limitation, not a bug.

    Return shape is intentionally identical to the old parser so the
    size-backfill loop calling this function needs zero changes:
      {
        "current_option_id": None,   # no longer available
        "sizes": [
          {"size": "M", "stock": None, "price": <overall>, "size_id": None},
          ...
        ],
        "option_stock": None,        # no longer per-color
        "color_name": "",            # ld+json lists ALL colors, not this URL
        "color_code": "",
        "category_tree": {"Level1": "...", ...},
        "all_options": [],
      }
    Returns None if no ld+json Product block is found or is unparseable.
    """
    # 1) Pull all ld+json script blocks from the page
    ld_blocks = re.findall(
        r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>',
        html, re.DOTALL | re.IGNORECASE
    )
    if not ld_blocks:
        return None

    # 2) Locate the block whose @type is "Product" (a BreadcrumbList block
    #    also appears; ignore it)
    product_data = None
    for blk in ld_blocks:
        try:
            parsed = json.loads(blk.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict) and parsed.get("@type") == "Product":
            product_data = parsed
            break
    if not product_data:
        return None

    # 3) Extract sizes — schema.org "size" is a list of strings (occasionally
    #    a single string for one-size products)
    size_field = product_data.get("size") or []
    if isinstance(size_field, str):
        size_field = [size_field]

    # 4) Extract the single overall price from offers
    offers = product_data.get("offers") or {}
    if isinstance(offers, list) and offers:
        offers = offers[0]
    try:
        overall_price = float(offers.get("price") or 0)
    except (TypeError, ValueError):
        overall_price = 0.0

    sizes = []
    for sz_val in size_field:
        sz_str = str(sz_val).strip()
        if not sz_str:
            continue
        sizes.append({
            "size":    sz_str,
            "stock":   None,           # per-size stock no longer exposed
            "price":   overall_price,  # single price applies to all sizes
            "size_id": None,
        })

    if not sizes:
        # No usable size data — treat as parse failure so the caller
        # (which checks `not page_data or not page_data.get("sizes")`)
        # skips this row cleanly instead of writing empty rows.
        return None

    # 5) Category tree from Product.category (e.g. "Men > Men Clothing > Men T-Shirts")
    cat_str = product_data.get("category") or ""
    cat_flat = {}
    if cat_str:
        parts = [p.strip() for p in cat_str.split(">") if p.strip()]
        for i, part in enumerate(parts, start=1):
            cat_flat[f"Level{i}"] = part

    return {
        "current_option_id": None,
        "sizes":             sizes,
        "option_stock":      None,
        "color_name":        "",
        "color_code":        "",
        "category_tree":     cat_flat,
        "all_options":       [],
    }

def fetch_lcw_product_page(session, url):
    """
    GET an LCW product page and parse its embedded JSON.
    Server returns gzip-compressed HTML (~60 KB on wire / ~350 KB decoded).
    Returns the dict from parse_lcw_page_data() or None.
    """
    try:
        res = execute_with_retry(session.get, url, max_retries=1, backoff=0,
                                 timeout=10, headers={
            "accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "accept-language": "en-US,en;q=0.9",
            "accept-encoding": "gzip, deflate, br",
            # v14.61: this was getting a clean HTTP 403 on nearly every URL
            # while the AJAX category endpoint (which sends these) sailed
            # through — a bare GET with none of a real navigation's headers
            # reads as a bot hitting the URL directly, not a browser
            # following a link. referer points at the domain root since we
            # don't know which listing page actually linked here.
            "referer":                   f"https://{url.split('/')[2]}/",
            "sec-fetch-dest":            "document",
            "sec-fetch-mode":            "navigate",
            "sec-fetch-site":            "same-origin",
            "upgrade-insecure-requests": "1",
        })
        if res.status_code == 200:
            return parse_lcw_page_data(res.text)
        print(f"  ⚠️ Size page HTTP {res.status_code}: {url}")
    except Exception as e:
        print(f"  ⚠️ Size fetch error: {e}")
    return None

def lcw_fetch_page(session, domain, category_id, page_index, headers,
                   seen_ids=None, category_params=None):
    url = (
        f"https://{domain}/en/ajax/ProductList/ProductListPageData"
        f"?xhrKeys=CategoryTreeId,xhrKeys"
        f"&CategoryTreeId={category_id}"
        f"&PageIndex={page_index}"
        f"&Layout=three-column"
    )
    body = {
        "CategoryParameterList":  category_params or [],
        "FilterListJson":         "[]",
        "LastSeenOptionIdsJson":  json.dumps(seen_ids or []),
    }
    try:
        # v14.33: shortened from timeout=30/max_retries=5 (the general-purpose
        # defaults). On a genuinely dead DataImpulse residential IP, those
        # defaults meant up to ~3 minutes (5 attempts x 30s + backoff) before
        # we even considered rotating to a new session — that's the entire
        # 4x slowdown after moving off Webshare. A live IP answers this
        # endpoint in 1-3s, so 12s/2-attempt is generous for a good peer and
        # cheap to burn through for a bad one.
        # v14.39: default deliberately UNCHANGED at 12s. The short timeout was
        # a correct response to Egypt's thin pool (burn bad peers fast rather
        # than wait 3 minutes on a dead one). Turkey's pool is much healthier,
        # so a longer timeout may now be affordable and could recover slow-but-
        # alive peers we currently discard — but that is a second variable, and
        # changing it in the same deploy as the country switch would make any
        # regression impossible to attribute. Exposed as a repo variable so it
        # can be tuned later without a code edit.
        res = execute_with_retry(session.post, url, json=body,
                                  timeout=env_int("LCW_PAGE_TIMEOUT", 12), headers=headers,
                                  max_retries=2, backoff=2, max_delay=15)
        if res.status_code not in [200, 404]:
            print(f"  ⚠️ LCW API unexpected HTTP {res.status_code} (cat={category_id}, page={page_index})")
            return None
        try:
            return res.json()
        except Exception:
            print(f"  ⚠️ LCW HTTP {res.status_code} but body is not JSON")
            return None
    except Exception as e:
        print(f"  ⚠️ LCW network fault (cat={category_id}, page={page_index}): {e}")
        return None

def lcw_fetch_page_resilient(session, domain, category_id, page_index, headers,
                              seen_ids=None, category_params=None, rotation_budget=None,
                              current_country=None):
    """
    v14.32: LCW's crawl is necessarily sticky — scrape_lcw primes one
    requests.Session (loads the category page first to pick up a cookie/WAF
    token) and reuses it for the whole run, so its DataImpulse sticky sessid
    pins the crawl to ONE specific residential home IP. If that particular
    peer is a flaky home connection, the entire run rides on it — which is
    exactly what happened in the July 8 run: near-every page failed after
    execute_with_retry's 5 attempts, with HTTP/2 SETTINGS-frame errors
    typical of a degraded last-mile connection, not a code/config problem.

    Fix: if a page still fails after its normal retries on the CURRENT
    session, rotate to a fresh sticky sessid (a different residential peer)
    and retry that one page once more before giving up on it. Returns
    (data, session) — session may have changed, and the caller should keep
    using the returned session for subsequent pages so a good IP, once
    found, is kept rather than being discarded after one lucky page.

    v14.34: v14.33's per-page rotation cap (2 rotations/page) had no
    RUN-WIDE ceiling — on a genuinely bad DataImpulse pool day (many
    consecutive bad residential peers, not just one flaky IP), nearly every
    page could independently burn its full 2 rotations, with nothing to
    stop that compounding across an entire multi-hundred-page crawl.
    Confirmed live: a run that normally takes ~22 minutes took 2.5 hours
    and was "full of retries" — this mechanism, not the LCW_SIZE_CAP pass
    (bounded to ~65 requests/run regardless of proxy health), is what
    actually drove that.

    Fix: `rotation_budget` is a single-element list (`[N]`) shared across
    the ENTIRE catalog crawl (all categories, all pages), passed in by the
    caller and decremented here on every rotation. Once it hits 0, this
    function stops rotating sessions entirely and just returns whatever the
    current (possibly bad) session gets on the normal retry attempts —
    degrading gracefully (some pages skipped, logged) instead of burning
    unbounded bandwidth fighting a bad proxy day to a standstill.
    """
    data = lcw_fetch_page(session, domain, category_id, page_index, headers,
                          seen_ids=seen_ids, category_params=category_params)
    attempts = 1
    while data is None and DATAIMPULSE_CONFIGURED and attempts < 3:
        if rotation_budget is not None and rotation_budget[0] <= 0:
            print(f"  ⚠️ [LCW] cat={category_id} page={page_index} failed — "
                  f"run-wide rotation budget exhausted. Skipping page "
                  f"instead of rotating further.")
            break
        print(f"  ⚠️ [LCW] cat={category_id} page={page_index} failed — "
              f"sticky IP looks bad (rotation {attempts}/2). Rotating to a "
              f"fresh DataImpulse session.")
        if rotation_budget is not None:
            rotation_budget[0] -= 1
        session, current_country = get_lcw_session(avoid_country=current_country)
        time.sleep(random.uniform(1, 2))
        data = lcw_fetch_page(session, domain, category_id, page_index, headers,
                              seen_ids=seen_ids, category_params=category_params)
        attempts += 1
    return data, session, current_country

# ── v14.41: LCW category-level checkpointing ─────────────────────────────────
#
# PROBLEM THIS SOLVES
# A single daily run that partially fails loses everything it didn't fetch,
# and the next attempt is 24 hours away — so a bad proxy hour costs a whole
# day of LCW data. The Jul 18 run banked 1,246 of ~5,500 men's products and
# discarded the rest.
#
# WHY CATEGORY LEVEL AND NOT PAGE LEVEL
# v14.9 exists because LCW paginates by OptionId (colour), so one model's
# colours are spread across pages. Price detection therefore runs ONCE at the
# end, over the full colour set. If we resumed mid-category, a model with
# colours on page 14 and page 15 would be detected twice on half its colours
# each time — manufacturing exactly the phantom up/down round-trips v14.9 was
# written to eliminate. Checkpointing whole categories keeps that invariant:
# a category's colour set is always assembled in a single pass or not at all.
#
# COST: a category that dies on page 50 of 55 is refetched from page 1.
# Accepted deliberately — correctness of price history outweighs bandwidth.
# v14.46 — LCW runs in two blocks a day (~05:30 and ~17:30 UTC), so the
# checkpoint is scoped by SLOT as well as date.
#
# Without this the two blocks share one completion record: whichever runs
# first marks every category complete for the date, and the second block reads
# that, skips the crawl, skips the size pass and exits in seconds. The morning
# run would have silently disabled the evening one — turning a deliberate
# second look at the day's prices back into a single daily snapshot, with no
# error to show for it.
#
# Retries WITHIN a block still resume correctly, because every attempt in the
# same block carries the same slot value.
def lcw_slot():
    """
    Which daily block this run belongs to: 'am' or 'pm'.

    The workflow passes LCW_SLOT explicitly. The clock fallback exists for
    manual triggers, where github.event.schedule is empty and the expression
    in the YAML yields nothing — a manual run at 06:00 should behave like the
    morning block, not silently land in the evening's checkpoint.
    """
    slot = (env_str("LCW_SLOT", "") or "").strip().lower()
    if slot in ("am", "pm"):
        return slot
    return "am" if datetime.now(timezone.utc).hour < 12 else "pm"


def load_lcw_progress(supabase, today):
    """Category IDs already fully scraped in THIS slot today. Empty on error."""
    slot = lcw_slot()
    try:
        res = safe_db_execute(
            supabase.table("lcw_scrape_progress")
            .select("category_id")
            .eq("scrape_date", today.isoformat())
            .eq("slot", slot)
            .eq("status", "complete")
        )
        return {r["category_id"] for r in (res.data or [])} if res else set()
    except Exception as e:
        print(f"  [LCW] Could not read checkpoint table ({e}). Treating as fresh.")
        return set()


def mark_lcw_progress(supabase, today, cat_id, cat_name, status,
                      pages_done=0, pages_total=0, pages_failed=0):
    """
    Record a category's outcome. Never raises — a checkpoint write failure
    must not kill a run that otherwise succeeded. Worst case we redo work.
    """
    try:
        safe_db_execute(
            supabase.table("lcw_scrape_progress").upsert({
                "scrape_date":  today.isoformat(),
                "slot":         lcw_slot(),
                "category_id":  cat_id,
                "category_name": cat_name,
                "status":       status,
                "pages_done":   pages_done,
                "pages_total":  pages_total,
                "pages_failed": pages_failed,
                "updated_at":   datetime.now(timezone.utc).isoformat(),
            }, on_conflict="scrape_date,slot,category_id")
        )
    except Exception as e:
        print(f"  [LCW] Checkpoint write failed for cat={cat_id} ({e}). Continuing.")


def _parse_lcw_price(v):
    if not v: return 0.0
    if isinstance(v, (int, float)): return float(v)
    s = "".join(c for c in str(v) if c.isdigit() or c == ".")
    return float(s) if s else 0.0

def _lcw_badge_price(item):
    """The ACTUAL price a customer pays, or 0.0 if not on campaign.

    v14.50 — around 2026-07-21 LCW moved the live sale price out of the flat
    fields the parser used (DiscountedPriceValue, MinOldPrice, ConvertedPrice*)
    — all of which now return 0/None on every item — into a nested campaign
    badge. Proven live 2026-07-26 via lcw_price_probe.py: item o-5208891 shows
    PriceValue=349 with CampaignBadges[0].DiscountedPrice=169 / DiscountRate=52 /
    ShowDiscountedPrice=true, matching the 169 (-52%) the website displays. This
    was the real "LCW prices frozen / zero price events since Jul 21" bug: every
    item read as its list price (== first_observed_price), so nothing ever moved.

    An item can carry several badges; we take the LOWEST DiscountedPrice among
    badges whose ShowDiscountedPrice is true — that is what the customer is
    actually charged. Returns 0.0 when there is no shown campaign discount, so
    the caller falls back to the flat list price (PriceValue).
    """
    if not item.get("HasCampaignBadges"):
        return 0.0
    prices = []
    for b in (item.get("CampaignBadges") or []):
        if isinstance(b, dict) and b.get("ShowDiscountedPrice"):
            p = _parse_lcw_price(b.get("DiscountedPrice"))
            if p and p > 0:
                prices.append(p)
    return min(prices) if prices else 0.0

# ── v14.41: detection tail extracted so early exits still commit ────────────
# Previously the circuit breaker did `return products_seen, price_changes`,
# which skipped snapshot-writing and price detection entirely — so a run that
# completed 3 of 4 categories before aborting wrote NO price data at all.
# With checkpointing, completed categories are real work worth keeping, so
# every exit path now funnels through here.
def _lcw_finalise(supabase, session, brand_name, domain, today,
                  lcw_model_records, lcw_model_info, prev_prices,
                  existing_snapshot_ids, products_seen, price_changes):
    if not lcw_model_records:
        print("  [LCW] No complete categories this run — nothing to detect.")
        return products_seen, price_changes
    print(f"  [LCW] Detection pass over {len(lcw_model_records)} models "
          f"from fully-completed categories.")
    # ── Single detection pass over the FULL colour set per model (v14.9) ──────
    # Now that every page/category has been crawled, lcw_model_records holds all
    # colours of each model. We snapshot once and detect once per model using a
    # stable median, so partial-page views can no longer manufacture phantom
    # up/down round-trips.
    snap_rows = build_snapshot_rows(brand_name, lcw_model_records, today, existing_snapshot_ids)
    if snap_rows:
        for i in range(0, len(snap_rows), 100):
            safe_db_execute(supabase.table("price_snapshots").insert(snap_rows[i:i+100]))

    for db_pid, records in lcw_model_records.items():
        if not records:
            continue
        curr_price = product_repr_price(records)
        v_base     = product_repr_baseline(records)
        if curr_price is None:
            continue
        last_p = prev_prices.get(db_pid)
        if last_p is None:
            prev_prices[db_pid] = curr_price
            continue
        if abs(last_p - curr_price) <= 0.01:
            continue
        direction = "down" if curr_price < last_p else "up"
        price_changes += 1
        sizes_in_stock = [r["_meta_size"] for r in records if r["_meta_available"] and r["_meta_size"]]
        if direction == "down" and v_base and curr_price < v_base:
            info = lcw_model_info.get(db_pid) or {}
            for sz in set(sizes_in_stock):
                find_and_alert_users(
                    supabase, session, brand_name, info.get("category", "uncategorized"),
                    sz, curr_price, info.get("desc", "LCW Item"),
                    info.get("url", f"https://{domain}"), v_base
                )
        honest_disc = round(((v_base - curr_price) / v_base) * 100, 2) if (v_base and curr_price < v_base) else None
        safe_db_execute(supabase.table("price_events").insert({
            "product_id":       db_pid, "brand": brand_name,
            "price_before":     last_p, "price_after": curr_price,
            "compare_at_price": records[0].get("_meta_compare"),
            "discount_pct":     honest_disc,
            "direction":        direction,
            "sizes_in_stock":   sizes_in_stock,
            "recorded_at":      datetime.now(timezone.utc).isoformat(),
        }))
        prev_prices[db_pid] = curr_price
        sync_snapshot_price(supabase, db_pid, today, curr_price)
    return products_seen, price_changes


def scrape_lcw(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids):
    print("  Executing LC Waikiki Catalog Engine (API mode)...")
    print(f"  [LCW] Proxy configured: {DATAIMPULSE_CONFIGURED}")
    _lcw_noop_today["flag"] = False   # v14.62: reset each call — see flag's set-site below
    products_seen, price_changes = 0, 0

    prev_prices = load_last_prices(supabase, brand_name)
    # v14.17: fop_done_ids is passed in from scrape_brand (derived from the
    # variant preload). LCW carried the biggest gain from gating these no-op
    # writes — ~5,000 products once daily — and now it doesn't even need the
    # separate full-products read to do it.
    existing_snapshot_ids = set()
    _snap_offset = 0
    while True:
        _snap = safe_db_execute(
            supabase.table("price_snapshots").select("product_id")
            .eq("brand", brand_name).eq("snapshot_date", str(today))
            .range(_snap_offset, _snap_offset + 999)
        )
        _rows = (_snap.data or []) if _snap else []
        for r in _rows:
            if r.get("product_id"):
                existing_snapshot_ids.add(r["product_id"])
        if len(_rows) < 1000:
            break
        _snap_offset += 1000
    print(f"  [LCW] {len(existing_snapshot_ids)} snapshots already exist for today.")

    headers = {
        "accept":          "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "origin":          f"https://{domain}",
        "referer":         f"https://{domain}/en/men-clothing-t-9",
        "sec-fetch-dest":  "empty",
        "sec-fetch-mode":  "cors",
        "sec-fetch-site":  "same-origin",
        "priority":        "u=1, i",
    }

    try:
        prime_url = f"https://{domain}/en/men-clothing-t-9"
        prime_headers = {
            "accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "accept-language": "en-US,en;q=0.9",
            "accept-encoding": "gzip, deflate, br",
            "cache-control":   "no-cache",
            "pragma":          "no-cache",
        }
        prime_res = execute_with_retry(
            session.get, prime_url, max_retries=2, backoff=3,
            timeout=20, headers=prime_headers
        )
        print(f"  [LCW] Session primed — HTTP {prime_res.status_code} "
              f"({len(prime_res.content) / 1024:.0f} KB)")
        time.sleep(random.uniform(2, 4))
    except Exception as e:
        print(f"  [LCW] Priming failed (will attempt API anyway): {e}")

    # v14.9: accumulate every colour of a model ACROSS all pages/categories, then
    # snapshot + detect ONCE after the crawl. LCW paginates by OptionId (colour),
    # so a single model's colours can land on different pages; per-page detection
    # then saw partial variant sets and manufactured symmetric phantom down/up
    # round-trips (e.g. 1099->599 on one page, 599->1099 on another) that also
    # polluted the flash-sale signal. One detection pass over the full colour set
    # gives a stable median and kills the artifact.
    lcw_model_records = {}   # db_pid -> [variant _meta records across the whole run]
    lcw_model_info    = {}   # db_pid -> {desc, category, url} for alerts

    # v14.34: run-wide session-rotation budget shared across the ENTIRE
    # catalog crawl (every category, every page). Prevents a bad-proxy-pool
    # day from compounding into unbounded rotations/retries — see the full
    # diagnosis in lcw_fetch_page_resilient's docstring. 8 rotations is
    # generous for a normal run (which needs ~0) while capping a truly bad
    # day to roughly 8 extra fresh-session round trips instead of one per
    # struggling page. Tune via LCW_ROTATION_BUDGET if needed.
    rotation_budget = [env_int("LCW_ROTATION_BUDGET", 8)]

    # v14.40: which country pool the current session is drawn from, so a
    # rotation can prefer a DIFFERENT pool. Set by scrape_brand when the
    # session was built; None just means "no preference on first rotation".
    lcw_country = getattr(session, "_khabar_country", None)
    if len(LCW_PROXY_COUNTRIES) > 1:
        print(f"  [LCW] Country pool: {','.join(LCW_PROXY_COUNTRIES)} "
              f"(starting in {lcw_country or 'unknown'})")

    # v14.38: circuit breaker for a pool-wide-bad-hour, not just one bad
    # peer. Diagnosed from the Jul 13 run: 9 different DataImpulse
    # residential IPs ALL failed identically (bare timeouts, HTTP/2
    # handshake errors, even DNS resolution through the proxy timing out)
    # — not the "one flaky peer" case rotation was built for. Once the
    # rotation budget hit 0, the run kept grinding for 63 more minutes,
    # skipping 128 pages one at a time, for near-zero data. If
    # CIRCUIT_BREAKER_LIMIT pages in a row fail completely, the route is
    # unwell right now — abort the LCW run cleanly instead of burning the
    # rest of the job for nothing. Next scheduled run tries again fresh.
    consecutive_failures  = [0]
    CIRCUIT_BREAKER_LIMIT = env_int("LCW_CIRCUIT_BREAKER", 6)
    total_failures        = [0]
    MAX_TOTAL_FAILURES    = env_int("LCW_MAX_FAILURES", 25)      # bail if the whole run racks up this many failed fetches
    LCW_TIME_BUDGET_SEC   = env_int("LCW_TIME_BUDGET_MIN", 15) * 60  # hard wall-clock cap (healthy run ≈ 12 min)
    lcw_start             = time.time()

    # v14.41: skip categories already completed today by an earlier run.
    LCW_CHECKPOINT = env_str("LCW_CHECKPOINT", "1").strip().lower() not in ("0", "false", "no", "off")
    done_categories = load_lcw_progress(supabase, today) if LCW_CHECKPOINT else set()
    if done_categories:
        print(f"  [LCW] Checkpoint: {len(done_categories)}/{len(LCW_CATEGORIES)} "
              f"categories already complete today — resuming with the rest.")
    # v14.42: do NOT return early here. Each category skips itself below when
    # already complete, so the loop costs nothing — and letting execution fall
    # through means the hourly runs still reach the size-enrichment pass at the
    # end of this function. That turns the spare runs into an automatic size
    # backfill (~150 URLs per run against the 5,200-URL backlog) instead of
    # exiting in three seconds having done nothing. v14.41 returned here and
    # silently gave the size pass exactly one shot per day.
    if LCW_CHECKPOINT and len(done_categories) >= len(LCW_CATEGORIES):
        print("  [LCW] All categories already scraped today — skipping the "
              "catalog crawl and going straight to the size pass.")
        _lcw_noop_today["flag"] = True

    # v14.43: how many categories this run actually attempted. If zero, the
    # run is a pure retry no-op (everything was already done by an earlier
    # run today) and must NOT fall through to the size pass — that would burn
    # ~10 minutes of proxy bandwidth per retry attempt for no reason.
    categories_crawled = 0

    categories_succeeded = 0
    while True:
        for cat in LCW_CATEGORIES:
            cat_id, cat_name, cat_gender = cat["id"], cat["name"], cat["gender"]
            cat_params = cat.get("params", [])
            if cat_id in done_categories:
                print(f"  [{cat_name}] Already complete today — skipping.")
                continue
            categories_crawled += 1

            # v14.41: buffer this category's records. They are merged into the
            # run-wide set ONLY if every page succeeded, so a partial category
            # never reaches price detection with an incomplete colour set.
            cat_model_records, cat_model_info = {}, {}
            cat_pages_done = cat_pages_failed = 0
            cat_failed_pages = []

            print(f"  [{cat_name}] Fetching page 1 to get total page count...")
            seen_ids   = []
            first_data, session, lcw_country = lcw_fetch_page_resilient(
                session, domain, cat_id, 1, headers,
                seen_ids=[], category_params=cat_params,
                rotation_budget=rotation_budget, current_country=lcw_country)
            if not first_data:
                consecutive_failures[0] += 1
                total_failures[0] += 1
                print(f"  ⚠️ [{cat_name}] Could not reach LCW API. Skipping.")
                if LCW_CHECKPOINT:
                    mark_lcw_progress(supabase, today, cat_id, cat_name, "partial",
                                      pages_done=0, pages_total=0, pages_failed=1)
                if consecutive_failures[0] >= CIRCUIT_BREAKER_LIMIT or total_failures[0] >= MAX_TOTAL_FAILURES:
                    reason = f"{consecutive_failures[0]} consecutive / {total_failures[0]} total page failures"
                    if _lcw_maybe_escalate_to_decodo(reason):
                        consecutive_failures[0] = 0
                        total_failures[0] = 0
                        rotation_budget[0] = env_int("LCW_ROTATION_BUDGET", 8)
                        session, lcw_country = get_lcw_session()
                        continue
                    print(f"  🛑 [LCW] {reason} — DataImpulse AND Decodo both look "
                          f"unhealthy right now, not one bad peer. Aborting LCW run "
                          f"early; will retry on the next scheduled run.")
                    return _lcw_finalise(supabase, session, brand_name, domain, today,
                                         lcw_model_records, lcw_model_info, prev_prices,
                                         existing_snapshot_ids, products_seen, price_changes)
                continue
            consecutive_failures[0] = 0

            catalog_meta = first_data.get("CatalogList") or {}
            total_items  = catalog_meta.get("ItemCount", 0)
            page_count   = catalog_meta.get("PageCount", 1)
            print(f"  [{cat_name}] {total_items} products across {page_count} pages.")

            # v14.41: worklist instead of a fixed range. A failed page is pushed
            # to the BACK of the queue rather than abandoned, so it is retried
            # later in the run against a different session/peer. Without this,
            # requiring a clean sweep of a 55-page category was unachievable: at
            # even a 3% per-page failure rate, P(at least one failure) ≈ 81%, so
            # categories would essentially never commit and the checkpoint would
            # be worse than useless. Verified by simulation before shipping.
            pending        = list(range(1, page_count + 1))
            page_attempts  = {}
            MAX_PAGE_ATTEMPTS = env_int("LCW_PAGE_ATTEMPTS", 3)

            while pending:
                if time.time() - lcw_start > LCW_TIME_BUDGET_SEC:
                    print(f"  🛑 [LCW] time budget exceeded "
                          f"(~{int((time.time()-lcw_start)/60)} min) — route too slow "
                          f"right now; aborting early, will retry next run.")
                    if LCW_CHECKPOINT:
                        mark_lcw_progress(supabase, today, cat_id, cat_name, "partial",
                                          cat_pages_done, page_count, cat_pages_failed)
                    return _lcw_finalise(supabase, session, brand_name, domain, today,
                                         lcw_model_records, lcw_model_info, prev_prices,
                                         existing_snapshot_ids, products_seen, price_changes)
                page_idx = pending.pop(0)
                data = first_data if page_idx == 1 else None
                if page_idx > 1:
                    time.sleep(random.uniform(1.2, 2.0))
                    data, session, lcw_country = lcw_fetch_page_resilient(
                        session, domain, cat_id, page_idx, headers,
                        seen_ids=seen_ids, category_params=cat_params,
                        rotation_budget=rotation_budget, current_country=lcw_country)
                    if not data:
                        consecutive_failures[0] += 1
                        total_failures[0] += 1
                        page_attempts[page_idx] = page_attempts.get(page_idx, 0) + 1
                        if page_attempts[page_idx] < MAX_PAGE_ATTEMPTS:
                            pending.append(page_idx)   # retry later, fresh peer
                            print(f"  ↩️ [{cat_name}] Page {page_idx} failed "
                                  f"(attempt {page_attempts[page_idx]}/{MAX_PAGE_ATTEMPTS}) "
                                  f"— re-queued for a later retry.")
                        else:
                            cat_pages_failed += 1
                            cat_failed_pages.append(page_idx)
                            print(f"  ⚠️ [{cat_name}] Page {page_idx} failed "
                                  f"{MAX_PAGE_ATTEMPTS}x. Giving up on this page.")
                        if consecutive_failures[0] >= CIRCUIT_BREAKER_LIMIT or total_failures[0] >= MAX_TOTAL_FAILURES:
                            reason = f"{consecutive_failures[0]} consecutive / {total_failures[0]} total page failures"
                            if _lcw_maybe_escalate_to_decodo(reason):
                                consecutive_failures[0] = 0
                                total_failures[0] = 0
                                rotation_budget[0] = env_int("LCW_ROTATION_BUDGET", 8)
                                session, lcw_country = get_lcw_session()
                                continue
                            print(f"  🛑 [LCW] {reason} — DataImpulse AND Decodo both "
                                  f"look unhealthy right now, not one bad peer. "
                                  f"Aborting LCW run early; will retry on the next "
                                  f"scheduled run.")
                            # This category is incomplete — discard its buffer so a
                            # partial colour set never reaches price detection.
                            if LCW_CHECKPOINT:
                                mark_lcw_progress(supabase, today, cat_id, cat_name, "partial",
                                                  cat_pages_done, page_count, cat_pages_failed)
                            return _lcw_finalise(supabase, session, brand_name, domain, today,
                                                 lcw_model_records, lcw_model_info, prev_prices,
                                                 existing_snapshot_ids, products_seen, price_changes)
                        continue

                consecutive_failures[0] = 0
                items = (data.get("CatalogList") or {}).get("Items") or []
                if not items:
                    print(f"  ⚠️ [{cat_name}] Page {page_idx} returned 0 items.")
                    break

                for _item in items:
                    _opt = _item.get("OptionId")
                    if _opt and _opt not in seen_ids:
                        seen_ids.append(_opt)

                batch_products, seen_ext_ids = [], set()
                for item in items:
                    model_id = item.get("ModelId")
                    if not model_id or str(model_id) in seen_ext_ids: continue
                    seen_ext_ids.add(str(model_id))
                    name       = (item.get("ProductDescription") or item.get("BrandPropertyDescription")
                                  or item.get("Name") or f"LCW-{model_id}")
                    breadcrumb = item.get("BreadCrump") or {}
                    category   = lcw_normalize_category(breadcrumb)
                    if category == "uncategorized" and name:
                        category = lcw_normalize_category({"Level3": name})
                    gender     = lcw_normalize_gender(breadcrumb, cat_gender)
                    model_url  = item.get("ModelUrl") or ""
                    url        = f"https://{domain}{model_url}" if model_url.startswith("/") else model_url
                    cat_raw    = breadcrumb.get("Level3") or breadcrumb.get("Level2") or ""
                    batch_products.append({
                        "brand": brand_name, "external_id": str(model_id), "name": name,
                        "category_raw":        cat_raw,
                        "category_normalized": category, "gender": gender,
                        "sizes_available": [], "url": url,
                        "image_url":   item.get("DefaultOptionImageUrl"),
                        "last_seen_at": datetime.now(timezone.utc).isoformat(), "is_active": True,
                        "delisted_at": None,
                        # v14.24: LCW's strongest signal for both sleeve length and
                        # fit/cut is the title — confirmed via live coverage check,
                        # so this brand uses build_attributes_extracted's default
                        # (title-first) priority order. Also picks up any v14.25
                        # dress/jacket/underwear/swimwear/bag attributes if this
                        # product's category matches one of those groups.
                        "attributes_extracted": build_attributes_extracted(
                            brand_name, category, cat_raw, name
                        ),
                    })

                if not batch_products: continue

                product_upsert_rows = []
                for i in range(0, len(batch_products), 100):
                    res_p = safe_db_execute(
                        supabase.table("products").upsert(batch_products[i:i+100], on_conflict="brand,external_id")
                    )
                    if res_p and res_p.data: product_upsert_rows.extend(res_p.data)
                product_id_map  = {row["external_id"]: row["id"] for row in product_upsert_rows}
                products_seen  += len(batch_products)

                # v16.0 fix: a model can appear multiple times in `items` (once
                # per colour). The old code wrote first_observed_price per-item
                # with an IS NULL guard, so whichever colour happened to come
                # first in the API response won — arbitrary, not the cheapest
                # colour. Now we compute the true minimum across all colours of
                # a model in this page before writing anything, once per model.
                model_min_fop = {}
                for item in items:
                    db_pid = product_id_map.get(str(item.get("ModelId")))
                    if not db_pid or db_pid in fop_done_ids:
                        continue
                    # v14.50: the actual selling price is the campaign-badge price
                    # when present (LCW moved it there — see _lcw_badge_price), else
                    # the flat list price. The old DiscountedPriceValue is dead (0).
                    full_val   = _parse_lcw_price(item.get("PriceValue") or item.get("Price"))
                    badge_val  = _lcw_badge_price(item)
                    fop = badge_val if badge_val > 0 else full_val
                    if fop > 0 and (db_pid not in model_min_fop or fop < model_min_fop[db_pid]):
                        model_min_fop[db_pid] = fop

                for db_pid, fop in model_min_fop.items():
                    safe_db_execute(
                        supabase.table("products")
                        .update({"first_observed_price": fop})
                        .eq("id", db_pid)
                        .is_("first_observed_price", "null")
                    )
                    fop_done_ids.add(db_pid)

                batch_variants, product_variant_tracking = [], {}
                for item in items:
                    model_id = item.get("ModelId")
                    db_pid   = product_id_map.get(str(model_id))
                    if not db_pid: continue
                    product_variant_tracking.setdefault(db_pid, [])
                    opt_id = item.get("OptionId")

                    # v14.44 — one-shot field inspector. LCW changes its payload
                    # shape without notice, and a renamed price field fails SILENTLY
                    # (everything reads as full price) rather than raising. Set the
                    # repo variable LCW_DEBUG_FIELDS=1 and read the next run's log to
                    # see the real keys and price-ish values on a live item, instead
                    # of guessing which field died. Off by default; prints once.
                    global _LCW_FIELDS_DUMPED
                    if env_str("LCW_DEBUG_FIELDS", "") == "1" and not _LCW_FIELDS_DUMPED:
                        _LCW_FIELDS_DUMPED = True
                        price_ish = {k: v for k, v in item.items()
                                     if any(t in k.lower() for t in
                                            ("price", "discount", "old", "amount"))}
                        print(f"  [LCW][DEBUG] item keys: {sorted(item.keys())}")
                        print(f"  [LCW][DEBUG] price-related fields: {price_ish}")

                    is_discounted  = bool(item.get("Discounted") or item.get("CurrentPricesAreDiscounted"))
                    discounted_val = _parse_lcw_price(item.get("DiscountedPriceValue"))
                    full_val       = _parse_lcw_price(item.get("PriceValue") or item.get("Price"))
                    old_val        = _parse_lcw_price(item.get("MinOldPrice"))
                    badge_val      = _lcw_badge_price(item)   # v14.50 — the real sale price

                    # v14.50 — PRICE RESOLUTION, campaign-badge first.
                    #
                    # Around 2026-07-21 LCW moved the live sale price into
                    # CampaignBadges[].DiscountedPrice and left the flat fields
                    # (DiscountedPriceValue, MinOldPrice, ConvertedPrice*) returning
                    # 0/None. Proven live 2026-07-26 (lcw_price_probe.py): o-5208891
                    # = PriceValue 349, badge DiscountedPrice 169, -52%, matching the
                    # website. Reading only the flat fields made every item resolve
                    # to its list price (== first_observed_price), which is why LCW
                    # showed frozen prices and zero price events for ~a week.
                    #
                    # Order: the badge price is the actual charge, so it wins. The
                    # legacy DiscountedPriceValue path is kept as a fallback in case
                    # LCW ever repopulates it. The numeric-min path (v14.44) stays as
                    # a last resort for any odd item that has an old-price field but
                    # no badge. Full list price only when nothing else is present.
                    candidates = [v for v in (full_val, old_val) if v and v > 0]
                    if badge_val and badge_val > 0:
                        price = badge_val
                    elif discounted_val and discounted_val > 0:
                        price = discounted_val
                    elif is_discounted and candidates:
                        price = min(candidates)
                    else:
                        price = full_val
                    if not price or price <= 0:
                        continue

                    # compare_at = the credible "before" price. With a badge sale the
                    # list price (PriceValue/full_val) is the genuine anchor, so use
                    # it directly; otherwise fall back to the highest prior field.
                    # Accepted only when it genuinely exceeds what is being charged
                    # (1% floor keeps rounding noise out of the discount signals).
                    if badge_val and full_val > price * 1.01:
                        compare_at = full_val
                    else:
                        highest_prior = max(candidates) if candidates else 0
                        compare_at    = highest_prior if highest_prior > price * 1.01 else None
                    if compare_at:
                        _LCW_DISCOUNTED_SEEN[0] += 1
                    _LCW_ITEMS_SEEN[0] += 1

                    is_avail   = int(item.get("AvailableStock") or 0) > 0
                    sku        = f"lcw_{opt_id}"

                    color_img_url = item.get("ColorImageUrl") or ""
                    color_name = None
                    if color_img_url:
                        m = re.search(r'/([^/]+)\.(png|jpg|jpeg|webp)$', color_img_url, re.IGNORECASE)
                        if m:
                            color_name = m.group(1).lower()
                    if not color_name:
                        color_name = item.get("MainColorHexCode") or None
                    # Translate the Turkish swatch filename into the English colour name
                    # that every other brand uses, so cross-brand colour queries (e.g.
                    # "what % of men's black bottoms got discounted") work without
                    # per-brand special-casing downstream.
                    color_name = normalize_lcw_color(color_name)

                    prev       = prev_stock_state.get(sku)
                    v_baseline = float(prev["first_observed_price"]) if (prev and prev.get("first_observed_price")) else price

                    batch_variants.append({
                        "product_id": db_pid, "external_sku": sku, "color": color_name,
                        # v14.18: "size" intentionally EXCLUDED from the upsert payload.
                        # LCW's catalog API doesn't include per-variant sizes — those come
                        # from product-page JSON (the backfill pass). Including size=None
                        # here made the upsert overwrite sizes populated by previous runs,
                        # forcing the backfill to redo work every run. Omitting the key
                        # means ON CONFLICT SET skips the column, preserving existing data.
                        #
                        # is_in_stock HERE is the COLOR-WIDE aggregate (AvailableStock > 0
                        # across every size of this color) — this field's ONLY writer for
                        # this row going forward (v14.22 FIX 1). The size-backfill pass
                        # below populates "size" on size-suffixed CHILD rows and no longer
                        # touches is_in_stock on THIS parent row at all.
                        "is_in_stock": is_avail, "first_observed_price": v_baseline,
                        "last_updated_at": datetime.now(timezone.utc).isoformat(),
                        "_meta_price": price, "_meta_compare": compare_at,
                        "_meta_baseline": v_baseline, "_meta_size": None,
                        "_meta_color": color_name, "_meta_available": is_avail,
                    })

                if batch_variants:
                    # v14.23: change-detection (see helper). LCW rows carry no
                    # "size" key so variant_needs_write skips the size comparison
                    # for them automatically.
                    rows_to_write, skipped_sku_to_id = apply_change_detection(
                        batch_variants, prev_stock_state, brand_name)
                    db_payload = [{**{k: v for k, v in r.items() if not k.startswith("_meta_")},
                               "delisted_at": None} for r in rows_to_write]
                    variant_upsert_rows = []
                    for i in range(0, len(db_payload), 100):
                        res_v = safe_db_execute(
                            supabase.table("product_variants").upsert(db_payload[i:i+100], on_conflict="external_sku")
                        )
                        if res_v and res_v.data: variant_upsert_rows.extend(res_v.data)
                    sku_to_id = {row["external_sku"]: row["id"] for row in variant_upsert_rows}
                    sku_to_id.update({k: v for k, v in skipped_sku_to_id.items() if v is not None})
                    for vr in batch_variants:
                        vr["variant_db_id"] = sku_to_id.get(vr["external_sku"])
                        product_variant_tracking[vr["product_id"]].append(vr)

                    # Per-variant (per-colour) stockout detection — correct at this grain,
                    # safe to run per page (each OptionId appears on exactly one page).
                    for db_pid, records in product_variant_tracking.items():
                        for rec in records:
                            prev_v = prev_stock_state.get(rec["external_sku"])
                            if prev_v:
                                detect_and_write_stockout(
                                    supabase, rec["variant_db_id"], db_pid, brand_name,
                                    rec["_meta_size"], None,
                                    prev_v["is_in_stock"], rec["_meta_available"],
                                    rec["_meta_price"], rec["_meta_baseline"]
                                )
                        # Accumulate this page's colours into the run-level model record
                        # set; price detection happens once, after the full crawl.
                        cat_model_records.setdefault(db_pid, []).extend(records)
                        if db_pid not in cat_model_info:
                            it = next((item for item in items
                                       if str(item.get("ModelId")) == next((k for k, v in product_id_map.items() if v == db_pid), None)), None)
                            if it:
                                cat_model_info[db_pid] = {
                                    "desc":     it.get("ProductDescription") or it.get("BrandPropertyDescription") or "LCW Item",
                                    "category": lcw_normalize_category(it.get("BreadCrump") or {}),
                                    "url":      f"https://{domain}{it.get('ModelUrl') or ''}",
                                }

                cat_pages_done += 1
                print(f"  [{cat_name}] Page {page_idx}/{page_count} — {len(batch_products)} products processed.")

            # ── v14.41: commit or discard this category, whole ───────────────────
            if cat_pages_failed == 0:
                for db_pid, recs in cat_model_records.items():
                    lcw_model_records.setdefault(db_pid, []).extend(recs)
                lcw_model_info.update(cat_model_info)
                if LCW_CHECKPOINT:
                    mark_lcw_progress(supabase, today, cat_id, cat_name, "complete",
                                      cat_pages_done, page_count, 0)
                categories_succeeded += 1
                print(f"  ✅ [{cat_name}] Complete — {cat_pages_done}/{page_count} pages, "
                      f"{len(cat_model_records)} models committed.")
            else:
                # Discarded on purpose. Committing a partial colour set would let
                # price detection see half a model's colours and invent a price
                # move that never happened (the v14.9 bug). Redone next run.
                if LCW_CHECKPOINT:
                    mark_lcw_progress(supabase, today, cat_id, cat_name, "partial",
                                      cat_pages_done, page_count, cat_pages_failed)
                print(f"  ⚠️ [{cat_name}] Incomplete — {cat_pages_failed} page(s) failed. "
                      f"Discarding {len(cat_model_records)} buffered models; "
                      f"category will be retried in full on the next run.")

        # v14.63: if every attempted category failed outright (none
        # succeeded) while DataImpulse is this run's provider, that's
        # the run-level version of the circuit breaker tripping — it
        # just never gets there via the per-page counter when the
        # catalog only has 2 categories total (see _lcw_maybe_escalate_
        # to_decodo's per-page design: 2 category-level failures can
        # never reach CIRCUIT_BREAKER_LIMIT=6). Escalate here instead
        # and retry the WHOLE catalog once on Decodo before giving up.
        if categories_crawled > 0 and categories_succeeded == 0:
            if _lcw_maybe_escalate_to_decodo(
                f"all {categories_crawled} attempted categories failed outright"):
                consecutive_failures[0] = 0
                total_failures[0] = 0
                rotation_budget[0] = env_int("LCW_ROTATION_BUDGET", 8)
                session, lcw_country = get_lcw_session()
                categories_crawled = 0
                continue
        break

    # v14.41: all exit paths funnel through _lcw_finalise so completed
    # categories are always committed, even on an early abort.
    products_seen, price_changes = _lcw_finalise(
        supabase, session, brand_name, domain, today,
        lcw_model_records, lcw_model_info, prev_prices,
        existing_snapshot_ids, products_seen, price_changes)

    # ── v14.43: skip the size pass on pure retry no-ops ──────────────────────
    # A scheduled retry that finds the day already complete should cost one
    # database read and nothing else. Only run the size pass when this run
    # actually did catalog work.
    if LCW_CHECKPOINT and categories_crawled == 0:
        print("  [LCW] Nothing crawled this run (day already complete) — "
              "skipping the size pass. Exiting.")
        return products_seen, price_changes

    # ── LCW size enrichment pass (rewritten v14.6) ────────────────────────────
    # Bandwidth math:
    #   - Pages return ~60 KB gzipped (server gzip enabled, verified 9 Jun 2026)
    #   - Catalog scrape uses ~870 MB/month — leaves ~130 MB/month headroom
    #   - SIZE_CAP=65 pages/day × 60 KB × 30 days = ~117 MB/month — fits 1 GB
    #
    # Throughput math:
    #   - Each fetch returns ALL sizes for the requested color (5-7 sizes typical)
    #     PLUS the list of every OTHER color of the same model (Options[])
    #   - We dedupe by URL stem (strip "-o-{optionId}" suffix) → fetch ONCE per model
    #   - One fetch populates one color's sizes immediately, and tells us the
    #     OptionId of every sibling color so future fetches know to skip them
    #   - 5,574 unique models in catalog ÷ 65/day = ~86 days to fully backfill
    #
    # Bot-safety:
    #   - 0.6-1.4s random sleep between fetches (≈40-65/min sustained)
    #   - All traffic goes through Egyptian residential proxy session
    #   - Same headers a real browser sends, no robotic patterns
    #
    # v14.22 FIX 1: this pass used to ALSO write is_in_stock onto the PARENT
    # (color-level, lcw_{opt_id}) row inside the `if i == 0` branch below,
    # using just the FIRST size's stock state. That collided with the catalog
    # pass above, which is the correct, color-wide source for that same field
    # (AvailableStock > 0 across every size). Whichever pass ran more recently
    # "won", and since the sizes[] array's order isn't guaranteed stable run to
    # run, the parent row could flip is_in_stock back and forth with NOTHING
    # about the product actually changing — confirmed live: several LCW SKUs
    # showed 3-5 consecutive "restock" events with ZERO "stockout" events
    # between them, which is only possible if a false transition was being
    # manufactured. The size pass no longer writes is_in_stock to the parent
    # row at all — see the full diagnosis in the v14.22 changelog at the top
    # of this file. Per-size stock is UNCHANGED and still correct: it's written
    # onto each size's own child row (the `else` branch a few lines down),
    # which was never part of this bug (each size has its own external_sku, so
    # those rows were never the parent row being double-written).
    # SIZE_CAP: how many LCW product pages to fetch for sizes per run.
    # Controlled by the LCW_SIZE_CAP repository variable so it can be raised
    # (to clear a backlog) or lowered (to conserve proxy bandwidth) WITHOUT
    # editing this file. Defaults to 65 if the variable isn't set.
    # v14.59: fresh session for the size pass. Reusing whatever `session` the
    # main category crawl ended on meant this ran on a potentially 30+ min
    # old DataImpulse sticky session — get_lcw_session()'s own docstring
    # notes sticky bindings last "up to ~30 min". A crawl that long left the
    # size pass with a dead tunnel: every request hung to the timeout
    # ceiling with no variation, the fingerprint of a black-holed connection
    # rather than a slow site. Symptom seen live: 100% "curl (28) Connection
    # timed out" across every URL in the size pass.
    size_session, _size_country = get_lcw_session(avoid_country=lcw_country)
    SIZE_CAP     = env_int("LCW_SIZE_CAP", 65)
    SIZE_TIMEOUT = 600   # 10 minutes hard ceiling — far less than the 180-min workflow limit
    print(f"  [LCW] Fetching sizes for variants missing data (cap: {SIZE_CAP}/run)...")

    try:
        # Pull all null-size LCW variant rows in one paginated sweep
        all_missing, miss_offset = [], 0
        while True:
            chunk = safe_db_execute(
                supabase.table("product_variants")
                .select("id, product_id, external_sku, color, is_in_stock, first_observed_price, products!inner(url, brand)")
                .eq("products.brand", "lc_waikiki")
                .is_("size", "null")
                .range(miss_offset, miss_offset + 999)
            )
            rows = (chunk.data or []) if chunk else []
            all_missing.extend(rows)
            if len(rows) < 1000:
                break
            miss_offset += 1000

        if not all_missing:
            print("  [LCW] All variants have size data. ✅")
            return products_seen, price_changes

        print(f"  [LCW] {len(all_missing)} variants need sizes across {len(set((r.get('products') or {}).get('url') or '' for r in all_missing))} URLs.")

        # Group rows by URL — each URL = one color = one variant row in our DB.
        # Multiple variant rows may map to the same product URL (defensive).
        url_to_rows = {}
        for row in all_missing:
            url = (row.get("products") or {}).get("url")
            if not url:
                continue
            url_to_rows.setdefault(url, []).append(row)

        # Process up to SIZE_CAP unique URLs
        urls_to_fetch = list(url_to_rows.keys())[:SIZE_CAP]
        fetched = populated_rows = 0
        size_pass_start = time.time()

        for url in urls_to_fetch:
            if time.time() - size_pass_start > SIZE_TIMEOUT:
                print(f"  [LCW] Size pass time limit reached — stopping early.")
                break

            page_data = fetch_lcw_product_page(size_session, url)
            fetched += 1

            if not page_data or not page_data.get("sizes"):
                time.sleep(random.uniform(0.6, 1.4))
                continue

            sizes      = page_data["sizes"]
            now_iso    = datetime.now(timezone.utc).isoformat()
            # Rescue the colour from the embedded JSON when the catalog couldn't
            # extract one (no ColorImageUrl and no MainColorHexCode → NULL parent).
            # cartOperationViewModel.Color is the per-OptionId colour name; it's
            # also Turkish, so we run it through the same translator.
            page_color = normalize_lcw_color(page_data.get("color_name"))

            # For EACH variant row sharing this URL (typically just one):
            # update first size on the existing row, insert new rows for remaining sizes.
            for row in url_to_rows[url]:
                product_id   = row.get("product_id")
                # If the parent row had no colour, use what the product page told us.
                # If both are missing, leave it NULL (better than guessing).
                color        = row.get("color") or page_color
                # v14.44 FIX: the fallback below is `prev_prices.get(product_id)`,
                # and prev_prices is MUTATED during the catalog pass to hold each
                # product's CURRENT price (see the `prev_prices[db_pid] = curr_price`
                # assignments in the engines above). It is therefore NOT a baseline
                # — it is today's price. Writing it into first_observed_price on a
                # row that already has a real baseline destroys the honest anchor
                # permanently, and it is destroyed in the direction that makes the
                # brand look like it never discounts.
                #
                # Proven live 2026-07-23: LC Waikiki had 640 recorded DOWN price
                # events, yet ZERO of its 12,748 active products sat below their
                # own first_observed_price at any depth. Both cannot be true. The
                # upsert below re-ran on every size pass and reset each child row's
                # baseline to the then-current (already discounted) price, so every
                # LCW discount measured as 0%. That silently removed the single
                # largest brand from L1-01, L1-10 and every product built on them.
                #
                # first_observed_price is now written ONLY when the row does not
                # already have one — see the guarded update after the upsert. This
                # is the same `.is_("first_observed_price", "null")` idiom already
                # used by the catalog passes in this file.
                fop          = row.get("first_observed_price") or prev_prices.get(product_id)
                # v14.22 FIX 1: parent_stock is STILL read here (used as the
                # fallback for a size whose own stock count is missing — see
                # size_in_stock below), but it is NEVER written back onto the
                # parent row anymore. It only ever flows into CHILD rows now.
                parent_stock = row.get("is_in_stock", True)

                for i, sz in enumerate(sizes):
                    # v14.47 — DO NOT fall back to parent_stock here.
                    #
                    # This used to read:
                    #   size_in_stock = (sz.get("stock",0)>0) if sz.get("stock") is not None else parent_stock
                    # The v14.27 ld+json rewrite means sz.get("stock") is now ALWAYS
                    # None (the schema.org source only exposes ONE overall
                    # availability, not per-size — see fetch_lcw_product_page's
                    # docstring). So this line ALWAYS fell through to parent_stock,
                    # for every size, on every run.
                    #
                    # That alone would just mean "color-level stock copied onto
                    # each size" — stale but roughly honest on day one. The real
                    # problem is this write only happens ONCE: the backfill loop
                    # above selects rows WHERE size IS NULL, so once a child row
                    # is created here (it starts non-null), no future run ever
                    # looks at it again. Whatever True/False got written on
                    # creation day is frozen forever, silently drifting from
                    # reality while still looking like a fresh per-size read to
                    # anyone querying it later.
                    #
                    # Confirmed live 2026-07-25: within one LCW product+color,
                    # sizes show DIFFERING stock in only 12 of 17,868 multi-size
                    # groups (0.1%) — vs 78.1% for a real per-size brand (Ravin)
                    # checked the same way. That is the fingerprint of a frozen
                    # copy, not live per-size data.
                    #
                    # Fix: write NULL — an honest "we don't know this size's
                    # stock" — instead of a value that will be wrong later but
                    # still reads as authoritative. The real branch (an actual
                    # per-size stock count) is left in place for if LCW's page
                    # ever exposes it again, or if this function is reused for a
                    # brand that does have per-size data.
                    size_in_stock = (sz.get("stock", 0) > 0) if sz.get("stock") is not None else None
                    size_value    = sz["size"]

                    if i == 0:
                        # v14.22 FIX 1: is_in_stock REMOVED from this payload.
                        # This branch updates the PARENT row (row["id"], the
                        # original lcw_{opt_id} color-level row) to attach the
                        # first size's name — but it must NEVER write that
                        # size's stock state onto the parent's is_in_stock,
                        # because the parent's is_in_stock means "is ANY size
                        # of this color available", a color-wide aggregate
                        # that only the catalog pass's AvailableStock read is
                        # entitled to set. Writing a single size's stock here
                        # is what manufactured the phantom restock/stockout
                        # flips — see the v14.22 changelog at the top of this
                        # file for the full live-data diagnosis.
                        update_payload = {
                            "size":            size_value,
                            "last_updated_at": now_iso,
                        }
                        if not row.get("color") and color:
                            update_payload["color"] = color
                        safe_db_execute(
                            supabase.table("product_variants")
                            .update(update_payload)
                            .eq("id", row["id"])
                        )
                    else:
                        # Child rows (one per additional size) are UNAFFECTED by
                        # FIX 1 — each has its OWN external_sku, so this is_in_stock
                        # write has always belonged to this row alone, never shared
                        # with the parent.
                        #
                        # v14.47 correction: the claim that used to sit here — "this
                        # is the correct, real per-size signal" — was wrong for LCW.
                        # See the v14.47 note above size_in_stock: LCW's source has
                        # carried no real per-size stock since the June 2026 ld+json
                        # rewrite, so is_in_stock is now written as NULL (honestly
                        # unknown) rather than a value copied from parent_stock that
                        # would freeze here and go stale. variant_baselines in
                        # khabar_lake.py also marks every LC Waikiki row
                        # size_level_reliable = FALSE, so nothing downstream should
                        # be reading size-grain stock for this brand regardless of
                        # what ends up in this column.
                        new_sku = f"{row['external_sku']}_{size_value.replace(' ', '_')}"
                        # first_observed_price deliberately ABSENT from this
                        # payload (v14.44). An upsert overwrites every column it
                        # names, so including it here reset the baseline of every
                        # pre-existing child row on every run.
                        safe_db_execute(
                            supabase.table("product_variants").upsert({
                                "product_id":           product_id,
                                "external_sku":         new_sku,
                                "color":                color,
                                "size":                 size_value,
                                "is_in_stock":          size_in_stock,
                                "delisted_at":          None,
                                "last_updated_at":      now_iso,
                            }, on_conflict="external_sku")
                        )
                        # Seed the baseline for genuinely NEW rows only. The
                        # .is_(null) guard makes this a no-op for any row that
                        # already carries a real first-sighting price, so the
                        # anchor can never be moved after it is set.
                        if fop is not None:
                            safe_db_execute(
                                supabase.table("product_variants")
                                .update({"first_observed_price": fop})
                                .eq("external_sku", new_sku)
                                .is_("first_observed_price", "null")
                            )
                populated_rows += 1

            # Polite delay to avoid pattern detection
            time.sleep(random.uniform(0.6, 1.4))

        print(f"  [LCW] Sizes: {fetched} pages fetched, {populated_rows} variant rows populated.")
    except Exception as e:
        print(f"  [LCW] Size population error (non-fatal): {e}")

    # v14.44 — DISCOUNT SANITY CHECK.
    #
    # The failure this guards against produced no error, no exception and no
    # missing rows. Prices kept arriving, snapshots kept being written, and the
    # only symptom was that compare_at_price was NULL on every row — which
    # nothing looked at. It survived nine days and ~100,000 observations before
    # a client-facing question exposed it.
    #
    # A full LCW catalog pass finding literally zero discounted items is not a
    # quiet market day; it means the price fields moved again. Anything above
    # zero is plausible and stays silent.
    seen, disc = _LCW_ITEMS_SEEN[0], _LCW_DISCOUNTED_SEEN[0]
    if seen:
        pct = 100.0 * disc / seen
        if disc == 0:
            print(f"  ⚠️  [LCW] DISCOUNT PARSE SUSPECT — 0 of {seen:,} items "
                  f"read as discounted. LCW's price fields have almost "
                  f"certainly been renamed again. Re-run with repo variable "
                  f"LCW_DEBUG_FIELDS=1 to dump the live payload keys.")
        else:
            print(f"  [LCW] Discount capture: {disc:,}/{seen:,} items ({pct:.1f}%).")

    return products_seen, price_changes

# ── DeFacto Scraper ───────────────────────────────────────────────────────────

def fetch_defacto_sizes_batch(session, domain, long_codes):
    """
    POST to CombinProductListByProductLongCode with a list of LongCodes.
    Returns a dict: {LongCode -> [{"size": str, "is_in_stock": bool}, ...]}

    Confirmed from browser Network tab (9 Jun 2026):
    - Method: POST
    - Content-Type: application/json
    - Body: ["LONGCODE1", "LONGCODE2", ...]
    - Response: {Data: [{LongCode, Sizes: [{SizeName, StockQuantity: null}, ...], Stock: N}, ...]}

    Per-size StockQuantity is always null — DeFacto does not expose it via API.
    We inherit is_in_stock from the parent variant's Stock > 0 field.
    """
    if not long_codes:
        return {}
    url = f"https://{domain}/en-eg/Catalog/CombinProductListByProductLongCode"
    try:
        res = execute_with_retry(
            session.post, url,
            json=long_codes,
            timeout=15,
            headers={
                "accept":           "*/*",
                "accept-language":  "en-US,en;q=0.9",
                "content-type":     "application/json; charset=UTF-8",
                "origin":           f"https://{domain}",
                "referer":          f"https://{domain}/en-eg/",
                "sec-fetch-dest":   "empty",
                "sec-fetch-mode":   "cors",
                "sec-fetch-site":   "same-origin",
                "x-requested-with": "XMLHttpRequest",
            }
        )
        if res.status_code != 200:
            print(f"  ⚠️ [DeFacto] CombinProduct HTTP {res.status_code}")
            return {}
        data = res.json()
        items = data.get("Data") or []
        result = {}
        for item in items:
            lc = item.get("ProductLongCode") or (item.get("DataLayer") or {}).get("LongCode")
            if not lc:
                continue
            # Use the outer Sizes array (has SizeName), stock inherited from Stock field
            raw_sizes = item.get("Sizes") or (item.get("DataLayer") or {}).get("Sizes") or []
            stock_total = int(item.get("ProductVariantMiniProductStock") or
                              (item.get("DataLayer") or {}).get("Stock") or 0)
            is_avail = stock_total > 0
            result[lc] = [
                {"size": sz["SizeName"], "is_in_stock": is_avail}
                for sz in raw_sizes if sz.get("SizeName")
            ]
        return result
    except Exception as e:
        print(f"  ⚠️ [DeFacto] CombinProduct batch error: {e}")
        return {}

def _defacto_find_items(data):
    """
    v14.7x -> v14.7x.2: locate every product dict ANYWHERE in a
    PartialIndexScrollResult payload, instead of trusting one hardcoded key.

    Confirmed via shape dump on a live response (2026-10-18, Count=1252 men /
    2096 women -- the real catalogue, not a block): DeFacto's rebuilt
    storefront no longer puts products in one array at all. Each product is
    its own page-layout cell: Data.SearchResponse.Template[i].columns[j]
    .content.widget.widgetContent is ONE product's dict, with its own Sizes /
    ProductPictures / DataLayer.Sizes lists nested inside it. 24 (or so)
    scattered single-product dicts, not one 24-element array -- which is
    exactly why the original version of this function (look for a LIST of
    dicts containing "LongCode") found nothing: there is no such list.

    Fix: walk every dict in the tree and collect each one that itself
    carries "LongCode", wherever it sits. Returns (path_description, items).
    """
    found = []
    def walk(o, path, depth):
        if depth > 20:
            return
        if isinstance(o, dict):
            if "LongCode" in o:
                found.append(o)
                return  # a product dict's own values don't nest another product
            for k, v in o.items():
                walk(v, f"{path}.{k}" if path else str(k), depth + 1)
        elif isinstance(o, list):
            for i, x in enumerate(o[:200]):
                walk(x, f"{path}[{i}]", depth + 1)
    walk(data, "", 0)
    return ("<scattered widgetContent nodes>", found)


def _defacto_shape_dump(data, label):
    """One-time structural dump for when the schema moves again: top-level
    Data keys, SearchResponse keys/Count, and the biggest lists of dicts with
    the keys of their first element (no cookies/headers, so it is log-safe)."""
    try:
        d = data.get("Data") if isinstance(data, dict) else None
        sr = (d or {}).get("SearchResponse") if isinstance(d, dict) else None
        print(f"     [{label}] Data keys={list(d.keys()) if isinstance(d, dict) else None}")
        if isinstance(sr, dict):
            print(f"     [{label}] SearchResponse keys={list(sr.keys())} Count={sr.get('Count')}")
        lists = []
        def walk(o, path, depth):
            if depth > 14:
                return
            if isinstance(o, list):
                if o and isinstance(o[0], dict):
                    lists.append((len(o), path, list(o[0].keys())[:30]))
                for i, x in enumerate(o[:60]):
                    walk(x, f"{path}[{i}]", depth + 1)
            elif isinstance(o, dict):
                for k, v in o.items():
                    walk(v, f"{path}.{k}" if path else str(k), depth + 1)
        walk(data, "", 0)
        for n, path, keys in sorted(lists, key=lambda t: -t[0])[:6]:
            print(f"     [{label}] list n={n} at {path or '<root>'} first-item keys={keys}")
    except Exception as e:
        print(f"     [{label}] shape dump failed: {e}")


def scrape_defacto(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids):
    """
    Scrapes DeFacto Egypt via the PartialIndexScrollResult API.
    """
    print(f"  [DeFacto] Starting catalog scrape (no proxy)...")
    products_seen, price_changes = 0, 0

    prev_prices = load_last_prices(supabase, brand_name)
    # v14.17: fop_done_ids passed in from scrape_brand (derived from the variant
    # preload) — the separate load_products_with_fop() read is gone.
    existing_snapshot_ids = set()
    _snap_offset = 0
    while True:
        _snap = safe_db_execute(
            supabase.table("price_snapshots").select("product_id")
            .eq("brand", brand_name).eq("snapshot_date", str(today))
            .range(_snap_offset, _snap_offset + 999)
        )
        _rows = (_snap.data or []) if _snap else []
        for r in _rows:
            if r.get("product_id"):
                existing_snapshot_ids.add(r["product_id"])
        if len(_rows) < 1000:
            break
        _snap_offset += 1000
    print(f"  [DeFacto] {len(existing_snapshot_ids)} snapshots already exist for today.")

    headers = {
        "accept":          "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "referer":         f"https://{domain}/en-eg/man-new-season",
        "sec-fetch-dest":  "empty",
        "sec-fetch-mode":  "cors",
        "sec-fetch-site":  "same-origin",
    }

    for cat in DEFACTO_CATEGORIES:
        cat_name   = cat["name"]
        cat_gender = cat["gender"]
        fx_sb1     = cat["fx_sb1"]
        fx_sb2     = cat["fx_sb2"]

        first_url = (
            f"https://{domain}/en-eg/Catalog/PartialIndexScrollResult"
            f"?page=1&SortOrder=0&pageSize=36"
            f"&fx_sb1={fx_sb1}&fx_sb2={fx_sb2}&PictureType=0"
        )

        print(f"  [{cat_name}] Fetching first page...")
        next_url   = first_url
        page_index = 0

        while next_url:
            page_index += 1
            try:
                res = execute_with_retry(
                    session.get, next_url, timeout=30, headers=headers
                )
            except Exception as e:
                print(f"  ⚠️ [DeFacto][{cat_name}] Page {page_index} network error: {e}")
                break

            if res.status_code != 200:
                print(f"  ⚠️ [DeFacto][{cat_name}] HTTP {res.status_code} on page {page_index}.")
                if page_index == 1:
                    print(f"  ⚠️ [DeFacto] First page blocked. Akamai may be rejecting the GitHub Actions IP.")
                break

            try:
                data = res.json()
            except Exception:
                print(f"  ⚠️ [DeFacto][{cat_name}] Page {page_index} returned non-JSON body.")
                break

            items = (data.get("Data") or {}).get("DataLayer") or []
            if not items:
                items = data.get("DataLayer") or []
            if not items:
                _path, items = _defacto_find_items(data)
                if items and page_index == 1:
                    _sr = ((data.get("Data") or {}).get("SearchResponse") or {})
                    print(f"  🔎 [DeFacto][{cat_name}] product list found at "
                          f"'{_path}' ({len(items)} items; site reports Count={_sr.get('Count')}).")
                    _first = items[0] if isinstance(items[0], dict) else {}
                    _pk = {k: _first[k] for k in _first if "price" in str(k).lower()}
                    print(f"     item keys={list(_first.keys())[:40]}")
                    print(f"     price-like fields={_pk}")

            if not items:
                if page_index == 1:
                    # v14.7x: an EMPTY FIRST PAGE is not "end of catalog" -- it
                    # is a failure (soft block returning an empty 200, or the
                    # response schema moved). Seen 2026-10-16..18: HTTP 200 +
                    # valid JSON + zero items for BOTH categories on every run
                    # after months of working, with no code change on our side.
                    # Print enough of the raw response that the next run tells
                    # us which one it is without another round-trip.
                    try:
                        _keys = list(data.keys()) if isinstance(data, dict) else type(data).__name__
                        _hdr  = {k: v for k, v in res.headers.items()
                                 if k.lower() in ("server", "content-type", "x-akamai-transformed",
                                                  "akamai-grn", "set-cookie", "cf-ray", "x-cache")}
                        print(f"  ⚠️ [DeFacto][{cat_name}] EMPTY FIRST PAGE (HTTP 200). "
                              f"body_len={len(res.text)} top_keys={_keys}")
                        print(f"     headers={_hdr}")
                        print(f"     body[:400]={res.text[:400]!r}")
                        _defacto_shape_dump(data, cat_name)
                    except Exception as _e:
                        print(f"  ⚠️ [DeFacto][{cat_name}] empty first page; diag failed: {_e}")
                else:
                    print(f"  [DeFacto][{cat_name}] Page {page_index} — no items. End of catalog.")
                break

            # ── Products upsert ───────────────────────────────────────────
            batch_products, seen_ext_ids = [], set()
            for item in items:
                long_code = item.get("LongCode")
                if not long_code or long_code in seen_ext_ids:
                    continue
                seen_ext_ids.add(long_code)

                name = item.get("Name") or item.get("GtmName") or f"DeFacto-{long_code}"

                cat_lvl3 = (item.get("CategoriesLvl3") or {}).get("CategoryName") or ""
                cat_lvl2 = (item.get("CategoriesLvl2") or {}).get("CategoryName") or ""
                cat_lvl1 = (item.get("CategoriesLvl1") or {}).get("CategoryName") or ""
                category_raw  = cat_lvl3 or cat_lvl2 or cat_lvl1 or ""
                category_norm = normalize_category(f"{category_raw} {name}")

                gender = cat_gender

                seo_name = item.get("SeoName") or ""
                variant_index = item.get("ProductVariantIndex") or ""
                if seo_name and variant_index:
                    product_url = f"https://{domain}/en-eg/{seo_name}-{variant_index}"
                else:
                    product_url = f"https://{domain}/en-eg/"

                batch_products.append({
                    "brand":               brand_name,
                    "external_id":         long_code,
                    "name":                name,
                    "category_raw":        category_raw,
                    "category_normalized": category_norm,
                    "gender":              gender,
                    "sizes_available":     [],
                    "url":                 product_url,
                    "image_url":           item.get("PictureName") or None,
                    "last_seen_at":        datetime.now(timezone.utc).isoformat(),
                    "is_active":           True,
                "delisted_at":         None,
                    # v14.24: DeFacto's titles are the strongest signal for
                    # both sleeve length and fit/cut (confirmed: 55%/61% live
                    # coverage) — default title-first priority order applies.
                    # Also picks up any v14.25 dress/jacket/underwear/swimwear/
                    # bag attributes if this product's category matches.
                    "attributes_extracted": build_attributes_extracted(
                        brand_name, category_norm, category_raw, name
                    ),
                })

            if not batch_products:
                break

            product_upsert_rows = []
            for i in range(0, len(batch_products), 100):
                res_p = safe_db_execute(
                    supabase.table("products").upsert(
                        batch_products[i:i+100], on_conflict="brand,external_id"
                    )
                )
                if res_p and res_p.data:
                    product_upsert_rows.extend(res_p.data)

            product_id_map  = {row["external_id"]: row["id"] for row in product_upsert_rows}
            products_seen  += len(batch_products)

            for item in items:
                db_pid = product_id_map.get(item.get("LongCode"))
                if not db_pid:
                    continue
                # v14.17: skip already-seeded products (fop_done_ids passed in).
                if db_pid in fop_done_ids:
                    continue
                disc_price = float(item.get("DiscountedPrice") or 0)
                full_price = float(item.get("Price") or 0)
                fop = disc_price if disc_price > 0 else full_price
                if fop > 0:
                    safe_db_execute(
                        supabase.table("products")
                        .update({"first_observed_price": fop})
                        .eq("id", db_pid)
                        .is_("first_observed_price", "null")
                    )
                    fop_done_ids.add(db_pid)

            # ── Variants upsert ───────────────────────────────────────────
            batch_variants, product_variant_tracking = [], {}
            for item in items:
                long_code = item.get("LongCode")
                db_pid    = product_id_map.get(long_code)
                if not db_pid:
                    continue
                product_variant_tracking.setdefault(db_pid, [])

                disc_price = float(item.get("DiscountedPrice") or 0)
                full_price = float(item.get("Price") or 0)

                if disc_price > 0 and disc_price < full_price:
                    price      = disc_price
                    compare_at = full_price
                else:
                    price      = full_price if full_price > 0 else disc_price
                    compare_at = None

                if price == 0:
                    continue

                stock_qty  = item.get("Stock") or 0
                is_avail   = int(stock_qty) > 0

                color_name = item.get("ColorGtmName") or item.get("ColorName") or None

                sku        = f"defacto_{long_code}"
                prev       = prev_stock_state.get(sku)
                v_baseline = float(prev["first_observed_price"]) if (prev and prev.get("first_observed_price")) else price

                batch_variants.append({
                    "product_id":          db_pid,
                    "external_sku":        sku,
                    "color":               color_name,
                    # v14.18: "size" intentionally EXCLUDED. DeFacto's catalog API
                    # doesn't include per-variant sizes — those come from
                    # CombinProductList. Including size=None here made the upsert
                    # overwrite sizes populated by previous runs' inline/backfill
                    # passes, forcing the backfill to redo ~5,000 variants every
                    # run (~1h40m wasted). Omitting the key means ON CONFLICT SET
                    # skips the column, preserving existing values.
                    "is_in_stock":         is_avail,
                    "first_observed_price": v_baseline,
                    "last_updated_at":     datetime.now(timezone.utc).isoformat(),
                    "_meta_price":         price,
                    "_meta_compare":       compare_at,
                    "_meta_baseline":      v_baseline,
                    "_meta_size":          None,
                    "_meta_color":         color_name,
                    "_meta_available":     is_avail,
                })

            if not batch_variants and page_index == 1:
                _f = items[0] if items and isinstance(items[0], dict) else {}
                print(f"  🛑 [DeFacto][{cat_name}] {len(items)} items parsed but NONE priced "
                      f"-- item schema changed (Price/DiscountedPrice/Stock missing). "
                      f"item keys={list(_f.keys())[:40]}")
                _defacto_shape_dump(data, cat_name)

            if batch_variants:
                # v14.23: change-detection. Note the size-population block below
                # keys off prev.get("size"), and any row skipped here by
                # definition has an UNCHANGED size (already in prev), so it would
                # never have been a size-fetch candidate anyway — the two are
                # consistent.
                rows_to_write, skipped_sku_to_id = apply_change_detection(
                    batch_variants, prev_stock_state, brand_name)
                db_payload = [{**{k: v for k, v in r.items() if not k.startswith("_meta_")},
                           "delisted_at": None} for r in rows_to_write]
                variant_upsert_rows = []
                for i in range(0, len(db_payload), 100):
                    res_v = safe_db_execute(
                        supabase.table("product_variants").upsert(
                            db_payload[i:i+100], on_conflict="external_sku"
                        )
                    )
                    if res_v and res_v.data:
                        variant_upsert_rows.extend(res_v.data)

                sku_to_id = {row["external_sku"]: row["id"] for row in variant_upsert_rows}
                sku_to_id.update({k: v for k, v in skipped_sku_to_id.items() if v is not None})
                for vr in batch_variants:
                    vr["variant_db_id"] = sku_to_id.get(vr["external_sku"])
                    product_variant_tracking[vr["product_id"]].append(vr)

                # ── Inline size population via batch API ──────────────────────
                # v14.14: only fetch sizes for variants that don't already have
                # one stored. The end-of-run backfill block (below) is the
                # safety net that catches anything still missing, so dropping
                # the redundant per-page rewrites loses no coverage — it just
                # stops ~23,500 no-op UPDATE round-trips per run on a fully
                # populated catalog.
                variants_needing_sizes = []
                for vr in batch_variants:
                    prev = prev_stock_state.get(vr["external_sku"])
                    if not prev or not prev.get("size"):
                        variants_needing_sizes.append(vr)

                page_long_codes = [
                    vr["external_sku"].replace("defacto_", "", 1)
                    for vr in variants_needing_sizes
                ]
                if page_long_codes:
                    size_map = fetch_defacto_sizes_batch(session, domain, page_long_codes)
                    now_iso_sz = datetime.now(timezone.utc).isoformat()
                    for vr in variants_needing_sizes:
                        lc    = vr["external_sku"].replace("defacto_", "", 1)
                        sizes = size_map.get(lc, [])
                        if not sizes or not vr.get("variant_db_id"):
                            continue
                        # v14.38 FIX: same dual-writer bug already found and
                        # fixed for LCW (see the v14.22 changelog at the top
                        # of this file). vr["variant_db_id"] here is the
                        # COLOR-LEVEL parent row (one per defacto_{long_code},
                        # not per size — see the batch_variants build above).
                        # Its is_in_stock is the color-wide aggregate and is
                        # ALREADY set correctly by the catalog pass just above
                        # (is_avail = stock_qty > 0, the real "is any size of
                        # this color purchasable" signal). This update used to
                        # ALSO overwrite that same field with sizes[0]'s stock
                        # state — one specific size, whichever happened to be
                        # first in that day's size-fetch response, order not
                        # guaranteed stable run to run. When that first size
                        # was OOS while other sizes were still available, this
                        # flipped the parent to False; the NEXT run's catalog
                        # pass then saw real stock (True) against that stale
                        # False baseline and logged a false restock — with no
                        # real stockout ever recorded. This is confirmed live:
                        # DeFacto shows 0 stockouts against 55 restocks, the
                        # exact signature of this bug. FIX: is_in_stock is
                        # removed from this payload entirely — only `size`
                        # and `last_updated_at` are written here now. The
                        # per-size CHILD rows below (sizes[1:]) are UNAFFECTED
                        # by this fix and keep their own correct per-size
                        # is_in_stock, same as the LCW fix.
                        safe_db_execute(
                            supabase.table("product_variants")
                            .update({"size": sizes[0]["size"], "last_updated_at": now_iso_sz})
                            .eq("id", vr["variant_db_id"])
                        )
                        for sz in sizes[1:]:
                            extra_sku = f"defacto_{lc}_{sz['size'].replace(' ', '_')}"
                            safe_db_execute(
                                supabase.table("product_variants").upsert({
                                    "product_id":           vr["product_id"],
                                    "external_sku":         extra_sku,
                                    "color":                vr.get("_meta_color"),
                                    "size":                 sz["size"],
                                    "is_in_stock":          sz["is_in_stock"],
                                    "first_observed_price": vr.get("_meta_baseline"),
                                    "delisted_at":          None,
                                    "last_updated_at":      now_iso_sz,
                                }, on_conflict="external_sku")
                            )

                snap_rows = build_snapshot_rows(brand_name, product_variant_tracking, today, existing_snapshot_ids)
                if snap_rows:
                    safe_db_execute(supabase.table("price_snapshots").insert(snap_rows))

                for db_pid, records in product_variant_tracking.items():
                    if not records:
                        continue
                    sizes_in_stock = [r["_meta_size"] for r in records if r["_meta_available"] and r["_meta_size"]]
                    for rec in records:
                        prev_v = prev_stock_state.get(rec["external_sku"])
                        if prev_v:
                            detect_and_write_stockout(
                                supabase, rec["variant_db_id"], db_pid, brand_name,
                                rec["_meta_size"], rec["_meta_color"],
                                prev_v["is_in_stock"], rec["_meta_available"],
                                rec["_meta_price"], rec["_meta_baseline"]
                            )
                    curr_price = product_repr_price(records)
                    v_base     = product_repr_baseline(records)
                    if curr_price is None:
                        continue
                    last_p = prev_prices.get(db_pid)
                    if last_p is None:
                        prev_prices[db_pid] = curr_price
                    elif abs(last_p - curr_price) > 0.01:
                        direction = "down" if curr_price < last_p else "up"
                        price_changes += 1

                        if direction == "down" and v_base and curr_price < v_base:
                            p_item = next((pi for pi in items
                                           if pi.get("LongCode") == next((k for k, v in product_id_map.items() if v == db_pid), None)), None)
                            if p_item:
                                p_name = p_item.get("Name") or p_item.get("GtmName") or "DeFacto Item"
                                seo    = p_item.get("SeoName") or ""
                                vidx   = p_item.get("ProductVariantIndex") or ""
                                p_url  = f"https://{domain}/en-eg/{seo}-{vidx}" if seo and vidx else f"https://{domain}"
                                cat_lvl3 = (p_item.get("CategoriesLvl3") or {}).get("CategoryName") or ""
                                p_cat  = normalize_category(f"{cat_lvl3} {p_name}")
                                for sz in set(sizes_in_stock):
                                    find_and_alert_users(
                                        supabase, session, brand_name, p_cat,
                                        sz, curr_price, p_name, p_url, v_base
                                    )

                        honest_disc = round(((v_base - curr_price) / v_base) * 100, 2) if (v_base and curr_price < v_base) else None
                        safe_db_execute(supabase.table("price_events").insert({
                            "product_id":       db_pid,
                            "brand":            brand_name,
                            "price_before":     last_p,
                            "price_after":      curr_price,
                            "compare_at_price": records[0].get("_meta_compare"),
                            "discount_pct":     honest_disc,
                            "direction":        direction,
                            "sizes_in_stock":   sizes_in_stock,
                            "recorded_at":      datetime.now(timezone.utc).isoformat(),
                        }))
                        prev_prices[db_pid] = curr_price
                        sync_snapshot_price(supabase, db_pid, today, curr_price)

            print(f"  [{cat_name}] Page {page_index} — {len(items)} items processed.")

            raw_next = (data.get("Data") or {}).get("NextDataUrl") or data.get("NextDataUrl")
            if raw_next:
                next_url = raw_next
                time.sleep(random.uniform(0.8, 1.5))
            else:
                print(f"  [{cat_name}] No NextDataUrl — end of catalog.")
                break

    # ── DeFacto backfill pass: fix any variants still missing sizes ─────────
    try:
        all_missing, miss_offset = [], 0
        while True:
            chunk = safe_db_execute(
                supabase.table("product_variants")
                .select("id, product_id, external_sku, color, is_in_stock, first_observed_price, products!inner(brand)")
                .eq("products.brand", brand_name)
                .is_("size", "null")
                .range(miss_offset, miss_offset + 999)
            )
            rows = (chunk.data or []) if chunk else []
            all_missing.extend(rows)
            if len(rows) < 1000:
                break
            miss_offset += 1000

        if all_missing:
            print(f"  [DeFacto] Backfilling sizes for {len(all_missing)} variants...")
            sku_to_row = {}
            long_codes = []
            for row in all_missing:
                lc = row["external_sku"].replace("defacto_", "", 1)
                sku_to_row[lc] = row
                long_codes.append(lc)

            populated = 0
            for batch_start in range(0, len(long_codes), 36):
                batch = long_codes[batch_start:batch_start + 36]
                size_map = fetch_defacto_sizes_batch(session, domain, batch)
                now_iso  = datetime.now(timezone.utc).isoformat()
                for lc, sizes in size_map.items():
                    if not sizes:
                        continue
                    row = sku_to_row.get(lc)
                    if not row:
                        continue
                    product_id = row.get("product_id")
                    color      = row.get("color")
                    fop        = row.get("first_observed_price") or prev_prices.get(product_id)
                    for i, sz in enumerate(sizes):
                        if i == 0:
                            # v14.38 FIX: same bug, same fix as the inline
                            # pass above — row["id"] here is also the
                            # COLOR-LEVEL parent row. is_in_stock removed
                            # from this payload; only the catalog pass may
                            # set it. See the full diagnosis in the inline
                            # size-population block earlier in this function.
                            safe_db_execute(
                                supabase.table("product_variants")
                                .update({"size": sz["size"], "last_updated_at": now_iso})
                                .eq("id", row["id"])
                            )
                        else:
                            sku = f"defacto_{lc}_{sz['size'].replace(' ', '_')}"
                            # v14.44 FIX: first_observed_price removed from this
                            # upsert for the same reason as the LCW size pass —
                            # an upsert overwrites every column it names, and
                            # `fop` falls back to prev_prices, which holds the
                            # CURRENT price, not a baseline. Re-running this
                            # backfill was silently re-anchoring existing rows
                            # to their already-discounted price.
                            safe_db_execute(
                                supabase.table("product_variants").upsert({
                                    "product_id":           product_id,
                                    "external_sku":         sku,
                                    "color":                color,
                                    "size":                 sz["size"],
                                    "is_in_stock":          sz["is_in_stock"],
                                    "delisted_at":          None,
                                    "last_updated_at":      now_iso,
                                }, on_conflict="external_sku")
                            )
                            # Seed only when absent — never move an existing anchor.
                            if fop is not None:
                                safe_db_execute(
                                    supabase.table("product_variants")
                                    .update({"first_observed_price": fop})
                                    .eq("external_sku", sku)
                                    .is_("first_observed_price", "null")
                                )
                    populated += 1
                time.sleep(random.uniform(0.5, 1.0))
            print(f"  [DeFacto] Backfill complete: {populated} variants populated.")
        else:
            print("  [DeFacto] All variants have size data. ✅")
    except Exception as e:
        print(f"  [DeFacto] Size backfill error (non-fatal): {e}")

    return products_seen, price_changes

# ── WooCommerce Scraper (Mobaco) — v14.19 rewrite ────────────────────────────
# WooCommerce ships a public, key-less "Store API" that powers its own cart/blocks
# and is enabled by default in WooCommerce core regardless of theme:
#   GET /wp-json/wc/store/v1/products?per_page=100&page=N   → JSON array
# Each product carries a `prices` object with amounts expressed in MINOR units as
# strings, plus the divisor to apply:
#   prices.price            "12000"   (current)
#   prices.regular_price    "15000"   (list price)
#   prices.sale_price       "12000"
#   prices.currency_minor_unit  2     → real price = int(amount) / 10**minor_unit
# We read currency_minor_unit from the response (never hardcode it) so a store with
# a 3-decimal currency can't silently make every price 10x wrong.
#
# v14.19 FIXES (confirmed against a live Mobaco product sample, 20 Jun 2026):
#
#   PROBLEM 1 — stock always true. The old code read the PRODUCT-level
#   `is_in_stock`, which WooCommerce's Store API sets to true as long as ANY
#   variation is purchasable. Every variant row inherited that one blanket
#   flag, so a single-variant stockout could never be detected — confirmed
#   via live query: 2,704 Mobaco variants, 100% in_stock, 0 stockout_events
#   in 9 days. FIX: each "variable" product's real variations now come from a
#   SEPARATE call — GET /products/{id}/variations — which the documented
#   WooCommerce Store API v1 schema returns with a PER-VARIATION is_in_stock
#   + price. This mirrors the same "second API call for the real per-unit
#   data" pattern already used for DeFacto (CombinProductList) and LCW
#   (product-page JSON).
#
#   PROBLEM 2 — colour collapsed to NULL for any multi-colour product. The
#   old `_woo_extract_sizes_colors()` returned a single colour only when
#   exactly one colour term existed product-wide, then cross-multiplied that
#   one colour against every size — which is simply wrong for any product
#   with 2+ colours (most of Mobaco's catalog; confirmed in the live sample:
#   2 of 3 sampled products had multiple colour terms and were the ones with
#   color=NULL in the DB). FIX: read each variation's actual attribute
#   pairing directly from `variations[].attributes[]`, so colour and size are
#   matched per real purchasable unit instead of guessed by cross-multiplying
#   a flat size list against one fallback colour.
#
#   KNOWN CEILING — NOT FIXABLE BY PARSING. Mobaco's `pa_colour` attribute
#   terms are internal SKU-style codes (e.g. "MS110148L143"), not human
#   colour words. Confirmed directly in the live sample: no human-readable
#   colour value exists anywhere in this API response, parent or variation
#   level. We do NOT invent a fake colour mapping — that would silently
#   manufacture false data, which is worse than an honest gap. The stored
#   `color` field for Mobaco will keep showing these codes; cross-brand
#   colour signals should EXCLUDE Mobaco until/unless a human-labelled source
#   is found. Size values ("N002", "J006"...) are the same kind of internal
#   code and have the same ceiling — but unlike colour, size strings are at
#   least usable for demand-by-size-CODE analysis within Mobaco alone
#   (consistent per garment line), so we keep storing them as-is.
#
# DESIGN DECISION: fetch /variations for EVERY variable product, EVERY run
# (~524 products total) rather than gating on missing data. Mobaco's catalog
# is small enough that this is cheap (one extra small-JSON call per product,
# no proxy needed), and "fetch all every run" avoids the kind of gating-state
# bugs that took several v14.x iterations to shake out on DeFacto and LCW —
# not worth importing that complexity for a brand this size.

WOO_SIZE_ATTR_HINTS  = ("size", "sizes", "مقاس", "المقاس")
WOO_COLOR_ATTR_HINTS = ("color", "colour", "colours", "colors", "لون", "اللون")

# v14.23: one-time-per-run diagnostic flag for the variation id-matching fix.
# Reset to {"done": False} at the top of scrape_woocommerce() so it prints
# once per scheduled run, not once per script lifetime.
_MOBACO_DIAG = {"done": False}

def _woo_price(amount, minor_unit):
    """Convert a WooCommerce minor-unit price string to a real number, safely."""
    try:
        if amount is None or amount == "":
            return 0.0
        return int(str(amount)) / (10 ** int(minor_unit))
    except (ValueError, TypeError):
        try:
            return float(amount)
        except (ValueError, TypeError):
            return 0.0

def _woo_first_image(product):
    """
    Robustly pull the first image URL from a Store API product. (v14.16)

    The Store API USUALLY returns `images` as a list of {"src": ...} dicts, but
    some Mobaco products return it as a DICT instead. Indexing a non-empty dict
    with [0] raises `KeyError: 0`, and because the image sits in the products
    dict literal, that error was discarding the ENTIRE product over a purely
    cosmetic field (confirmed: products 1207002 and 1204625 went missing this
    way). This handles list, dict, bare string, empty, and missing without ever
    raising — it returns None when there is no usable URL, so a weird image
    shape costs us only the thumbnail, never the product.
    """
    imgs = product.get("images")
    if not imgs:
        return None
    first = None
    if isinstance(imgs, list):
        first = imgs[0] if imgs else None
    elif isinstance(imgs, dict):
        first = next(iter(imgs.values()), None)
    if isinstance(first, dict):
        return first.get("src")
    if isinstance(first, str):
        return first
    return None

def _woo_build_term_lookup(product):
    """
    attr_name (lowercased) -> {slug (lowercased) -> human-facing term name}.
    For Mobaco today the "human-facing term name" is itself an internal SKU
    code (see ceiling note above) — this function is honest about resolving
    whatever name WooCommerce actually stores, it does not improve on it.
    """
    lookup = {}
    for attr in product.get("attributes") or []:
        name = (attr.get("name") or "").strip().lower()
        terms = attr.get("terms") or []
        lookup[name] = {
            str(t.get("slug", "")).strip().lower(): t.get("name")
            for t in terms if t.get("slug") is not None
        }
    return lookup

def _woo_resolve_variation_attrs(variation, term_lookup):
    """
    Given one entry from product.variations[] (raw {name, value} slug pairs)
    and the product's term_lookup, resolve which value is the size label and
    which is the colour label using the WOO_*_ATTR_HINTS, same hint strings
    the rest of the codebase uses. Returns (size_or_None, color_or_None).

    v14.23: no longer returns a lookup_key. Matching against the live
    /variations endpoint now happens on the variation's own numeric `id`
    (see fetch_mobaco_variations' v14.23 changelog) — attribute name/value
    text is only used here for what it's actually reliable for: resolving
    human-facing size/colour labels to store in the database.
    """
    size_val, color_val = None, None
    for a in (variation.get("attributes") or []):
        aname = (a.get("name") or "").strip().lower()
        aval  = (a.get("value") or "").strip().lower()
        if not aname:
            continue
        resolved = term_lookup.get(aname, {}).get(aval, aval)
        if any(h in aname for h in WOO_SIZE_ATTR_HINTS):
            size_val = resolved
        elif any(h in aname for h in WOO_COLOR_ATTR_HINTS):
            color_val = resolved
    return size_val, color_val

def fetch_mobaco_variations(session, domain, product_id):
    """
    GET the real per-variation price + stock for one product via the
    documented WooCommerce Store API v1 endpoint:
        GET /wp-json/wc/store/v1/products/{id}/variations
    Returns {variation_id (int): {"price", "compare_at", "is_in_stock", "sku"}}.
    Returns {} on ANY failure (network, bad JSON, unexpected shape) — caller
    falls back to product-level price/stock for that one variation rather
    than raising, matching the fault-isolation pattern used everywhere else
    in this engine.

    v14.23: keyed by the variation's own numeric `id` instead of a
    reconstructed (attr_name, attr_value) tuple. See the v14.23 changelog
    entry at the top of this file for the full diagnosis — in short, the
    parent product's embedded variations[] list and this dedicated endpoint
    are NOT guaranteed to describe attributes the same way (one can use a
    human label like "Size" / "N001", the other a taxonomy slug like
    "pa_size" / "n001"), so building a matching key from name/value text
    matched 0% of the time across the entire brand. The variation `id` field
    is the one place both responses are guaranteed to agree, since they're
    two different views of the exact same WordPress post object.
    """
    url = f"https://{domain}/wp-json/wc/store/v1/products/{product_id}/variations"
    try:
        res = execute_with_retry(
            session.get, url, max_retries=2, backoff=2, timeout=PROXY_HTTP_TIMEOUT,
            headers={
                "accept":          "application/json, text/plain, */*",
                "accept-language": "en-US,en;q=0.9",
                "referer":         f"https://{domain}/",
            }
        )
        if res.status_code != 200:
            return {}
        rows = res.json()
        if not isinstance(rows, list):
            return {}
    except Exception:
        return {}

    result = {}
    for row in rows:
        try:
            var_id = row.get("id")
            if not var_id:
                continue
            prices = row.get("prices") or {}
            minor  = prices.get("currency_minor_unit", 2)
            cur    = _woo_price(prices.get("price"), minor)
            reg    = _woo_price(prices.get("regular_price"), minor)
            if cur <= 0:
                continue
            result[int(var_id)] = {
                "price":       cur,
                "compare_at":  reg if reg > cur else None,
                "is_in_stock": bool(row.get("is_in_stock", False)),
                "sku":         row.get("sku") or "",
            }
        except Exception:
            continue
    return result


# ── v14.60 WooCommerce engine upgrade ─────────────────────────────────────────
# PROBLEM: v14.19 fetched variations with ONE extra HTTP call per variable
# product, strictly serial, with a 1.0-1.8s sleep each (~12+ min for 524
# products, far worse through a residential proxy with 5 retries x 45-60s).
# A single stall or a proxy-tier re-run pushed the whole job past its timeout,
# and the Shopify group shared that job, so Woo failures took everything down.
#
# FIX (3 layers, best first):
#   1. BULK: GET /products?type=variation&per_page=100 returns ALL variations
#      of the store, 100 per page (~27 calls for Mobaco instead of ~524).
#      Verified at runtime — if the store ignores type=variation we detect it
#      and drop to layer 2 automatically.
#   2. BOUNDED PARALLEL per-product fetch (WOO_WORKERS, default 3, with a
#      global request spacing) when bulk is unsupported.
#   3. TIME BUDGET (WOO_TIME_BUDGET, default 2400s per brand): the brand stops
#      cleanly instead of hanging; the rest is picked up next run.
# DATA INTEGRITY: if a variable product's real variation data could not be
# fetched, that product is SKIPPED this run. The old behaviour fell back to
# parent-level price/stock, which fabricates "in stock" for every size and
# produces fake restock/stockout events.
import threading
from concurrent.futures import ThreadPoolExecutor

WOO_TIME_BUDGET = int(os.environ.get("WOO_TIME_BUDGET") or "2400")
WOO_WORKERS     = max(1, int(os.environ.get("WOO_WORKERS") or "3"))
WOO_MIN_GAP     = float(os.environ.get("WOO_MIN_GAP") or "0.4")
WOO_BULK_PAGE_RETRIES = max(0, int(os.environ.get("WOO_BULK_PAGE_RETRIES") or "4"))
_woo_gap_lock   = threading.Lock()
_woo_last_req   = {"t": 0.0}

def _woo_pace():
    """Global spacing between Woo requests across all worker threads."""
    with _woo_gap_lock:
        wait = _woo_last_req["t"] + WOO_MIN_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        _woo_last_req["t"] = time.time()

def _woo_parse_variation_row(row):
    """One Store API variation row -> (id, live dict) or None."""
    try:
        var_id = row.get("id")
        if not var_id:
            return None
        prices = row.get("prices") or {}
        minor  = prices.get("currency_minor_unit", 2)
        cc     = prices.get("currency_code")
        if cc and cc.upper() != "EGP":
            return None
        cur = _woo_price(prices.get("price"), minor)
        reg = _woo_price(prices.get("regular_price"), minor)
        if cur <= 0:
            return None
        return int(var_id), {
            "price": cur, "compare_at": reg if reg > cur else None,
            "is_in_stock": bool(row.get("is_in_stock", False)),
            "sku": row.get("sku") or "",
        }
    except Exception:
        return None

def fetch_woo_variations_bulk(session, domain, deadline):
    """
    Layer 1. Returns (var_map, complete) or (None, False) if the store does not
    support type=variation. complete=False means a page failed mid-way; callers
    still use what was fetched but skip products with no match.

    v14.65 FIX: a non-200 or non-JSON page used to be swallowed silently and
    treated as "bulk unsupported" / "stop here", with no log line at all.
    On Coup (9,543 variations / ~96 pages through the Cloudflare-protected
    proxy tier) this silently truncated the fetch to ~7-8 pages (700-800 rows)
    out of 9,543, which then caused 536+ products to be skipped per run with
    no visible cause. Now: (1) every failed page is logged with status/body,
    (2) a failing page (page > 1) gets its own retry-with-backoff (up to
    WOO_BULK_PAGE_RETRIES) before the fetch gives up, since a transient
    Cloudflare/proxy blip on page 8 of 96 should not discard pages 9-96.
    """
    headers = {"accept": "application/json, text/plain, */*",
               "accept-language": "en-US,en;q=0.9",
               "referer": f"https://{domain}/"}
    var_map, page = {}, 1
    while True:
        if time.time() > deadline:
            print(f"  ⚠️ [WooCommerce][bulk] time budget hit during bulk fetch (page {page}, {len(var_map)} variations so far).")
            return var_map, False
        url = f"https://{domain}/wp-json/wc/store/v1/products?type=variation&per_page=100&page={page}"
        rows, attempt = None, 0
        while attempt <= WOO_BULK_PAGE_RETRIES:
            try:
                _woo_pace()
                res = execute_with_retry(session.get, url, max_retries=3, timeout=PROXY_HTTP_TIMEOUT, headers=headers)
                if res.status_code == 200:
                    try:
                        rows = res.json()
                    except Exception:
                        rows = None
                        print(f"  ⚠️ [WooCommerce][bulk] page {page} HTTP 200 but non-JSON body "
                              f"(attempt {attempt+1}/{WOO_BULK_PAGE_RETRIES+1}): {res.text[:150]!r}")
                else:
                    print(f"  ⚠️ [WooCommerce][bulk] page {page} HTTP {res.status_code} "
                          f"(attempt {attempt+1}/{WOO_BULK_PAGE_RETRIES+1}, server={res.headers.get('server')}, "
                          f"cf-mitigated={res.headers.get('cf-mitigated')}): {res.text[:150]!r}")
            except Exception as e:
                print(f"  ⚠️ [WooCommerce][bulk] page {page} request failed "
                      f"(attempt {attempt+1}/{WOO_BULK_PAGE_RETRIES+1}): {e}")
            if isinstance(rows, list):
                break
            attempt += 1
            if attempt <= WOO_BULK_PAGE_RETRIES:
                time.sleep(min(30, 2 ** attempt) + random.uniform(0, 1))
        if not isinstance(rows, list):
            print(f"  ⚠️ [WooCommerce][bulk] page {page} gave up after {WOO_BULK_PAGE_RETRIES+1} attempts "
                  f"— stopping with {len(var_map)} variations from {page-1} completed page(s).")
            return (var_map, False) if page > 1 else (None, False)
        if not rows:
            break
        if page == 1:
            # Detect "param ignored": a real variation list has parent ids and
            # type == variation. A normal product list means unsupported.
            looks_ok = all((r.get("type") == "variation") or (r.get("parent") or 0) > 0 for r in rows[:10])
            if not looks_ok:
                print("  [WooCommerce][bulk] type=variation not supported by this store -> per-product mode.")
                return None, False
        for r in rows:
            parsed = _woo_parse_variation_row(r)
            if parsed:
                var_map[parsed[0]] = parsed[1]
        if len(rows) < 100:
            break
        page += 1
    print(f"  [WooCommerce][bulk] {len(var_map)} variations in {page} page(s).")
    return var_map, True

_woo_tls = threading.local()

def _woo_fetch_one(brand_name, domain, product_id, deadline):
    """Layer 2 worker. Own session per thread (curl_cffi sessions are not thread-safe)."""
    if time.time() > deadline:
        return product_id, None
    sess = getattr(_woo_tls, "s", None)
    if sess is None:
        sess = get_shopify_session(brand_name)
        _woo_tls.s = sess
    _woo_pace()
    data = fetch_mobaco_variations(sess, domain, product_id)
    return product_id, (data or None)

def fetch_woo_variations_parallel(brand_name, domain, product_ids, deadline):
    out = {}
    with ThreadPoolExecutor(max_workers=WOO_WORKERS) as ex:
        for pid, data in ex.map(lambda i: _woo_fetch_one(brand_name, domain, i, deadline), product_ids):
            if data:
                out[pid] = data
    return out

def scrape_woocommerce(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids):
    """
    Scrapes a WooCommerce store via the public Store API.

    v14.19: now fetches each variable product's REAL per-variation price +
    stock via a second call to /products/{id}/variations (see header comment
    above for the full rationale). Simple products (type != "variable", no
    variations[]) are unchanged — one variant row from the product-level
    price/stock, exactly as before, since there is no finer grain available.
    """
    print(f"  [WooCommerce] Starting Store API scrape (no proxy)...")
    products_seen, price_changes = 0, 0
    PER_PAGE = 100
    _MOBACO_DIAG["done"] = False  # v14.23: reset so the diagnostic prints once per run
    _deadline = time.time() + WOO_TIME_BUDGET
    _bulk_map, _bulk_complete = fetch_woo_variations_bulk(session, domain, _deadline)
    print(f"  [WooCommerce] variation mode: {'BULK' if _bulk_map is not None else 'PER-PRODUCT x' + str(WOO_WORKERS)}")
    _woo_skipped = 0

    prev_prices = load_last_prices(supabase, brand_name)
    # v14.17: fop_done_ids passed in from scrape_brand (derived from the variant
    # preload) — the separate load_products_with_fop() read is gone.
    existing_snapshot_ids = set()
    _snap_offset = 0
    while True:
        _snap = safe_db_execute(
            supabase.table("price_snapshots").select("product_id")
            .eq("brand", brand_name).eq("snapshot_date", str(today))
            .range(_snap_offset, _snap_offset + 999)
        )
        _rows = (_snap.data or []) if _snap else []
        for r in _rows:
            if r.get("product_id"):
                existing_snapshot_ids.add(r["product_id"])
        if len(_rows) < 1000:
            break
        _snap_offset += 1000
    print(f"  [WooCommerce] {len(existing_snapshot_ids)} snapshots already exist for today.")

    headers = {
        "accept":          "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "referer":         f"https://{domain}/",
    }

    page = 1
    while True:
        if time.time() > _deadline:
            print(f"  ⚠️ [WooCommerce] time budget ({WOO_TIME_BUDGET}s) reached at page {page}; stopping cleanly.")
            break
        url = f"https://{domain}/wp-json/wc/store/v1/products?per_page={PER_PAGE}&page={page}"
        try:
            _woo_pace()
            res = execute_with_retry(session.get, url, max_retries=3, timeout=PROXY_HTTP_TIMEOUT, headers=headers)
        except Exception as e:
            print(f"  ⚠️ [WooCommerce] Page {page} network error: {e}")
            break
        if res.status_code != 200:
            if page == 1:
                print(f"  ⚠️ [WooCommerce] HTTP {res.status_code} on first page — Store API "
                      f"may be disabled or path differs. Body: {res.text[:160]}")
            break
        try:
            products = res.json()
        except Exception:
            print(f"  ⚠️ [WooCommerce] Page {page} returned non-JSON body.")
            break
        if not isinstance(products, list) or not products:
            break

        # ── Products upsert ───────────────────────────────────────────────
        # v14.14: each per-product iteration is individually try/excepted so a
        # single malformed item is skipped (with a traceback for diagnosis)
        # rather than crashing the entire brand. Mobaco specifically has been
        # the failure source — until we name the offending field we want every
        # other product on the page to still get scraped.
        batch_products, seen_ext_ids = [], set()
        _woo_bad_currency = 0
        for p in products:
            try:
                # v14.52: exact currency guard. If Woo is ever put on a non-eg
                # pool and the store runs a geo-currency plugin, the Store API
                # returns a different currency_code — skip those products so a
                # non-EGP price can never reach first_observed_price/snapshots.
                _cc = (p.get("prices") or {}).get("currency_code")
                if _cc and _cc.upper() != "EGP":
                    _woo_bad_currency += 1
                    continue
                pid = p.get("id")
                if not pid or str(pid) in seen_ext_ids:
                    continue
                seen_ext_ids.add(str(pid))
                name = _html_unescape(p.get("name") or f"{brand_name}-{pid}")
                cats = [_html_unescape(c.get("name", "")) for c in (p.get("categories") or [])]
                category_raw  = cats[0] if cats else ""
                category_norm = normalize_category(f"{' '.join(cats)} {name}")
                gender        = normalize_gender(cats, "", name)
                batch_products.append({
                    "brand":               brand_name,
                    "external_id":         str(pid),
                    "name":                name,
                    "category_raw":        category_raw,
                    "category_normalized": category_norm,
                    "gender":              gender,
                    "sizes_available":     [],
                    "url":                 p.get("permalink") or f"https://{domain}/",
                    "image_url":           _woo_first_image(p),
                    "last_seen_at":        datetime.now(timezone.utc).isoformat(),
                    "is_active":           True,
                "delisted_at":         None,
                    # v14.29: WooCommerce Store API exposes date_created.
                    "source_published_at": p.get("date_created"),
                    # v14.24: Mobaco is in SLEEVE_LENGTH_CATEGORY_FIRST_BRANDS
                    # (some sleeve-length signal in category_raw); for fit/cut
                    # it uses the default title-first order — Mobaco wasn't a
                    # category-dominant brand for that attribute. Also picks up
                    # any v14.25 dress/jacket/underwear/swimwear/bag attributes
                    # if this product's category matches.
                    "attributes_extracted": build_attributes_extracted(
                        brand_name, category_norm, category_raw, name
                    ),
                })
            except Exception as e:
                _pid = (p or {}).get("id", "?")
                print(f"  ⚠️ [WooCommerce] Skipping product id={_pid} during products build: {e}")
                traceback.print_exc()
                continue
        if not batch_products:
            break

        product_upsert_rows = []
        for i in range(0, len(batch_products), 100):
            res_p = safe_db_execute(
                supabase.table("products").upsert(batch_products[i:i+100], on_conflict="brand,external_id")
            )
            if res_p and res_p.data:
                product_upsert_rows.extend(res_p.data)
        product_id_map  = {row["external_id"]: row["id"] for row in product_upsert_rows}
        products_seen  += len(batch_products)

        for p in products:
            try:
                db_pid = product_id_map.get(str(p.get("id")))
                if not db_pid:
                    continue
                if db_pid in fop_done_ids:
                    continue
                prices = p.get("prices") or {}
                minor  = prices.get("currency_minor_unit", 2)
                cur    = _woo_price(prices.get("price"), minor)
                if cur > 0:
                    safe_db_execute(
                        supabase.table("products")
                        .update({"first_observed_price": cur})
                        .eq("id", db_pid)
                        .is_("first_observed_price", "null")
                    )
                    fop_done_ids.add(db_pid)
            except Exception as e:
                _pid = (p or {}).get("id", "?")
                print(f"  ⚠️ [WooCommerce] Skipping product id={_pid} during FOP seed: {e}")
                traceback.print_exc()
                continue

        # ── Variants upsert — v14.60: bulk map or bounded-parallel prefetch ──
        batch_variants, product_variant_tracking = [], {}
        _page_var_cache = {}
        if _bulk_map is None:
            _need = [p["id"] for p in products if p.get("variations")]
            _page_var_cache = fetch_woo_variations_parallel(brand_name, domain, _need, _deadline)
        for p in products:
            try:
                db_pid = product_id_map.get(str(p.get("id")))
                if not db_pid:
                    continue
                product_variant_tracking.setdefault(db_pid, [])

                parent_prices = p.get("prices") or {}
                parent_minor  = parent_prices.get("currency_minor_unit", 2)
                parent_cur    = _woo_price(parent_prices.get("price"), parent_minor)
                parent_reg    = _woo_price(parent_prices.get("regular_price"), parent_minor)
                parent_on_sale = bool(p.get("on_sale"))
                parent_avail   = bool(p.get("is_in_stock", True))

                variations = p.get("variations") or []

                if not variations:
                    # Simple product, unchanged behaviour: one row from the
                    # product-level price/stock (there is no finer grain).
                    if parent_cur <= 0 or parent_cur > 1_000_000:
                        continue
                    compare_at = parent_reg if (parent_on_sale and parent_reg > parent_cur) else None
                    sku        = f"{brand_name}_{p['id']}"
                    prev       = prev_stock_state.get(sku)
                    v_baseline = float(prev["first_observed_price"]) if (prev and prev.get("first_observed_price")) else parent_cur
                    batch_variants.append({
                        "product_id": db_pid, "external_sku": sku, "color": None, "size": None,
                        "is_in_stock": parent_avail, "first_observed_price": v_baseline,
                        "last_updated_at": datetime.now(timezone.utc).isoformat(),
                        "_meta_price": parent_cur, "_meta_compare": compare_at, "_meta_baseline": v_baseline,
                        "_meta_size": None, "_meta_color": None, "_meta_available": parent_avail,
                    })
                    continue

                # Variable product: fetch REAL per-variation price + stock.
                # One extra call per product, every run, by design (524
                # products total — cheap, simplest to reason about, no
                # gating state to get wrong).
                if _bulk_map is not None:
                    var_data = _bulk_map
                else:
                    var_data = _page_var_cache.get(p["id"]) or {}
                # v14.60: no real variation data -> skip product (never fabricate stock).
                if not any(v.get("id") and int(v["id"]) in var_data for v in variations):
                    _woo_skipped += 1
                    continue
                term_lookup = _woo_build_term_lookup(p)

                # v14.23: one-time diagnostic on the FIRST variable product of
                # the run only — confirms whether the id-based match is
                # actually landing now. Printed once (not per-product) so it's
                # easy to spot in the run log without flooding it. If
                # var_data is non-empty but still produces zero matches against
                # this product's variation ids, that's a second-order surprise
                # worth seeing immediately rather than silently falling back
                # again exactly like before.
                if not _MOBACO_DIAG["done"]:
                    _MOBACO_DIAG["done"] = True
                    sample_ids = [v.get("id") for v in variations[:5]]
                    matched = sum(1 for vid in sample_ids if vid and int(vid) in var_data)
                    print(f"  [WooCommerce][diag] product={p.get('id')} "
                          f"variations_endpoint_rows={len(var_data)} "
                          f"sample_variation_ids={sample_ids} "
                          f"matched={matched}/{len(sample_ids)}")

                for var in variations:
                    try:
                        var_id = var.get("id")
                        size_val, color_val = _woo_resolve_variation_attrs(var, term_lookup)
                        # v14.23: match on the variation's own numeric id — the
                        # one field guaranteed to mean the same thing in both
                        # the parent product's variations[] summary and the
                        # dedicated /variations endpoint response. See
                        # fetch_mobaco_variations' changelog for why the old
                        # attribute-tuple key never matched.
                        live = var_data.get(int(var_id)) if var_id else None

                        if live:
                            cur, compare_at, is_avail = live["price"], live["compare_at"], live["is_in_stock"]
                        else:
                            # v14.60: variation not in live data (hidden/unpublished) -> skip,
                            # never substitute parent values.
                            continue

                        if cur <= 0 or cur > 1_000_000:
                            continue

                        sku_suffix = f"_{var_id}" if var_id else f"_{size_val or ''}{color_val or ''}"
                        sku        = f"{brand_name}_{p['id']}{sku_suffix}"
                        prev       = prev_stock_state.get(sku)
                        v_baseline = float(prev["first_observed_price"]) if (prev and prev.get("first_observed_price")) else cur

                        batch_variants.append({
                            "product_id": db_pid, "external_sku": sku,
                            "color": color_val, "size": size_val,
                            "is_in_stock": is_avail, "first_observed_price": v_baseline,
                            "last_updated_at": datetime.now(timezone.utc).isoformat(),
                            "_meta_price": cur, "_meta_compare": compare_at, "_meta_baseline": v_baseline,
                            "_meta_size": size_val, "_meta_color": color_val, "_meta_available": is_avail,
                        })
                    except Exception as e:
                        print(f"  ⚠️ [WooCommerce] Skipping variation on product {p.get('id')}: {e}")
                        continue


            except Exception as e:
                _pid = (p or {}).get("id", "?")
                print(f"  ⚠️ [WooCommerce] Skipping product id={_pid} during variants build: {e}")
                traceback.print_exc()
                continue

        if batch_variants:
            # v14.23: change-detection (see helper).
            rows_to_write, skipped_sku_to_id = apply_change_detection(
                batch_variants, prev_stock_state, brand_name)
            db_payload = [{**{k: v for k, v in r.items() if not k.startswith("_meta_")},
                           "delisted_at": None} for r in rows_to_write]
            variant_upsert_rows = []
            for i in range(0, len(db_payload), 100):
                res_v = safe_db_execute(
                    supabase.table("product_variants").upsert(db_payload[i:i+100], on_conflict="external_sku")
                )
                if res_v and res_v.data:
                    variant_upsert_rows.extend(res_v.data)
            sku_to_id = {row["external_sku"]: row["id"] for row in variant_upsert_rows}
            sku_to_id.update({k: v for k, v in skipped_sku_to_id.items() if v is not None})
            for vr in batch_variants:
                vr["variant_db_id"] = sku_to_id.get(vr["external_sku"])
                product_variant_tracking[vr["product_id"]].append(vr)

            snap_rows = build_snapshot_rows(brand_name, product_variant_tracking, today, existing_snapshot_ids)
            if snap_rows:
                safe_db_execute(supabase.table("price_snapshots").insert(snap_rows))

            for db_pid, records in product_variant_tracking.items():
                try:
                    if not records:
                        continue
                    sizes_in_stock = [r["_meta_size"] for r in records if r["_meta_available"] and r["_meta_size"]]
                    for rec in records:
                        prev_v = prev_stock_state.get(rec["external_sku"])
                        if prev_v:
                            detect_and_write_stockout(
                                supabase, rec["variant_db_id"], db_pid, brand_name,
                                rec["_meta_size"], rec["_meta_color"],
                                prev_v["is_in_stock"], rec["_meta_available"],
                                rec["_meta_price"], rec["_meta_baseline"]
                            )
                    curr_price = product_repr_price(records)
                    v_base     = product_repr_baseline(records)
                    if curr_price is None:
                        continue
                    last_p = prev_prices.get(db_pid)
                    if last_p is None:
                        prev_prices[db_pid] = curr_price
                    elif abs(last_p - curr_price) > 0.01:
                        direction = "down" if curr_price < last_p else "up"
                        price_changes += 1
                        if direction == "down" and v_base and curr_price < v_base:
                            prod = next((p for p in products if str(p.get("id")) ==
                                         next((k for k, v in product_id_map.items() if v == db_pid), None)), None)
                            if prod:
                                cats  = [c.get("name", "") for c in (prod.get("categories") or [])]
                                p_cat = normalize_category(f"{' '.join(cats)} {prod.get('name','')}")
                                p_url = prod.get("permalink") or f"https://{domain}/"
                                for sz in set(sizes_in_stock):
                                    find_and_alert_users(
                                        supabase, session, brand_name, p_cat,
                                        sz, curr_price, prod.get("name", "Item"), p_url, v_base
                                    )
                        honest_disc = round(((v_base - curr_price) / v_base) * 100, 2) if (v_base and curr_price < v_base) else None
                        safe_db_execute(supabase.table("price_events").insert({
                            "product_id":       db_pid, "brand": brand_name,
                            "price_before":     last_p, "price_after": curr_price,
                            "compare_at_price": records[0].get("_meta_compare"),
                            "discount_pct":     honest_disc,
                            "direction":        direction, "sizes_in_stock": sizes_in_stock,
                            "recorded_at":      datetime.now(timezone.utc).isoformat(),
                        }))
                        prev_prices[db_pid] = curr_price
                        sync_snapshot_price(supabase, db_pid, today, curr_price)
                except Exception as e:
                    print(f"  ⚠️ [WooCommerce] Skipping product db_pid={db_pid} during detection: {e}")
                    traceback.print_exc()
                    continue

        print(f"  [WooCommerce] Page {page} — {len(batch_products)} products processed.")
        if len(products) < PER_PAGE:
            break
        page += 1

    if _woo_skipped:
        print(f"  ⚠️ [WooCommerce] {_woo_skipped} variable product(s) skipped (no live variation data).")
    return products_seen, price_changes


# ── v14.64 Magento GraphQL engine (Mobaco) ───────────────────────────────────
# WHY: Mobaco left WooCommerce for a headless Nuxt storefront on a Magento
# backend. /wp-json/... now returns the storefront's HTML page (HTTP 200, not
# JSON), which is why the Woo scraper has been frozen for weeks. Verified live:
# https://mobaco.hypernode.io/graphql answers anonymous product queries from a
# datacenter IP with no proxy (311 products, EGP).
# One paginated query returns product + every variant's price and stock, so no
# per-product calls are needed at all.
import html as _html
def _html_unescape(t):
    try:
        return _html.unescape(t or "")
    except Exception:
        return t or ""

MAGENTO_GQL_ENDPOINTS = {
    "mobaco": ["https://mobaco.hypernode.io/graphql", "https://mobaco.com/graphql"],
}
MAGENTO_PAGE_SIZE = 40
_MAGE_PRICE = "price_range{minimum_price{final_price{value currency} regular_price{value}}}"
MAGENTO_QUERY = (
    "query($page:Int!,$size:Int!){products(search:\"\",pageSize:$size,currentPage:$page){"
    "total_count page_info{total_pages current_page}"
    "items{__typename sku name url_key canonical_url stock_status "
    "small_image{url} categories{name} " + _MAGE_PRICE + " "
    "... on ConfigurableProduct{variants{attributes{code label} "
    "product{sku stock_status " + _MAGE_PRICE + "}}}}}}"
)

def _mage_price(pr):
    """price_range -> (final, regular, currency) or (0,0,None)."""
    try:
        mp = (pr or {}).get("minimum_price") or {}
        fin = mp.get("final_price") or {}
        reg = mp.get("regular_price") or {}
        return float(fin.get("value") or 0), float(reg.get("value") or 0), fin.get("currency")
    except Exception:
        return 0.0, 0.0, None

def _mage_parse_item(item, brand_name, domain):
    """
    One GraphQL item -> (product_row_fields, variants) or None.
    variants: list of dict(sku, size, color, price, compare_at, in_stock).
    Configurable products with no usable variants are skipped (never fabricate
    stock from the parent).
    """
    sku = item.get("sku")
    if not sku:
        return None
    name = _html_unescape(item.get("name") or f"{brand_name}-{sku}")
    cats = [_html_unescape(c.get("name", "")) for c in (item.get("categories") or []) if c]
    url = item.get("canonical_url") or ""
    if not url.startswith("http") or "hypernode.io" in url:
        key = item.get("url_key") or ""
        url = f"https://{domain}/en/{key}" if key else f"https://{domain}/"
    img = ((item.get("small_image") or {}).get("url")) or None
    variants = []
    if item.get("__typename") == "ConfigurableProduct":
        for v in (item.get("variants") or []):
            vp = v.get("product") or {}
            vsku = vp.get("sku")
            fin, reg, cur = _mage_price(vp.get("price_range"))
            if not vsku or fin <= 0 or (cur and cur.upper() != "EGP"):
                continue
            size = color = None
            for a in (v.get("attributes") or []):
                code = (a.get("code") or "").lower()
                label = (a.get("label") or "").strip() or None
                if "color" in code or "colour" in code:
                    color = label
                elif "size" in code:
                    size = label
                elif size is None and color is None:
                    size = label
            variants.append({"sku": vsku, "size": size, "color": color, "price": fin,
                             "compare_at": reg if reg > fin else None,
                             "in_stock": (vp.get("stock_status") == "IN_STOCK")})
    else:
        fin, reg, cur = _mage_price(item.get("price_range"))
        if fin > 0 and not (cur and cur.upper() != "EGP"):
            variants.append({"sku": sku, "size": None, "color": None, "price": fin,
                             "compare_at": reg if reg > fin else None,
                             "in_stock": (item.get("stock_status") == "IN_STOCK")})
    if not variants:
        return None
    return {"sku": sku, "name": name, "cats": cats, "url": url, "image": img}, variants

def _mage_fetch_page(sessions, endpoints, page):
    """POST one page. Tries each endpoint/session combo; returns parsed 'products' dict or None."""
    body = {"query": MAGENTO_QUERY, "variables": {"page": page, "size": MAGENTO_PAGE_SIZE}}
    # 2026-11-04: UNVERIFIED HYPOTHESIS, shipped as a cheap experiment.
    # mobaco: compare_at_price NULL on every observation and 0/419 products
    # off their first_observed_price since this engine went live. That could
    # be a cached response (mobaco.hypernode.io is Hypernode-hosted) OR the
    # store simply never changes prices; I could not hit the endpoint to
    # tell. No-cache headers + a per-request nonce cost nothing, and the raw
    # price_range print below shows what the API actually returns.
    hdrs = {"content-type": "application/json", "accept": "application/json",
            "accept-language": "en-US,en;q=0.9",
            "cache-control": "no-cache, no-store, must-revalidate",
            "pragma": "no-cache"}
    _nonce = f"_={int(time.time() * 1000)}"
    for ep in endpoints:
        _ep = f"{ep}{'&' if '?' in ep else '?'}{_nonce}"
        for sess in sessions:
            try:
                _woo_pace()
                r = execute_with_retry(sess.post, _ep, max_retries=3, backoff=3,
                                       timeout=PROXY_HTTP_TIMEOUT, json=body, headers=hdrs)
                if r.status_code != 200:
                    print(f"  ⚠️ [Magento] {ep} HTTP {r.status_code}: {r.text[:120]!r}")
                    continue
                j = r.json()
                if j.get("errors") and not (j.get("data") or {}).get("products"):
                    print(f"  ⚠️ [Magento] {ep} GraphQL errors: {str(j['errors'])[:300]}")
                    continue
                prods = (j.get("data") or {}).get("products")
                if prods is not None:
                    return prods
            except Exception as e:
                print(f"  ⚠️ [Magento] {ep} request failed: {str(e)[:120]}")
    return None

def scrape_magento(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids):
    print("  [Magento] Starting GraphQL scrape...")
    products_seen, price_changes = 0, 0
    endpoints = MAGENTO_GQL_ENDPOINTS.get(brand_name) or [f"https://{domain}/graphql"]
    sessions = [requests.Session(impersonate="chrome124"), session]   # direct first, tier session as fallback
    _deadline = time.time() + WOO_TIME_BUDGET
    prev_prices = load_last_prices(supabase, brand_name)
    existing_snapshot_ids, _off = set(), 0
    while True:
        _snap = safe_db_execute(
            supabase.table("price_snapshots").select("product_id")
            .eq("brand", brand_name).eq("snapshot_date", str(today)).range(_off, _off + 999))
        _rows = (_snap.data or []) if _snap else []
        existing_snapshot_ids.update(r["product_id"] for r in _rows if r.get("product_id"))
        if len(_rows) < 1000:
            break
        _off += 1000

    page, total_pages = 1, 1
    while page <= total_pages:
        if time.time() > _deadline:
            print(f"  ⚠️ [Magento] time budget reached at page {page}; stopping cleanly.")
            break
        data = _mage_fetch_page(sessions, endpoints, page)
        if data is None:
            print(f"  ⚠️ [Magento] page {page} failed on every endpoint; stopping.")
            break
        total_pages = int(((data.get("page_info") or {}).get("total_pages")) or 1)
        items = data.get("items") or []
        if not items:
            break

        if page == 1:
            for _it in items[:3]:
                if _it.get("__typename") == "ConfigurableProduct":
                    _pr = ((_it.get("variants") or [{}])[0].get("product") or {}).get("price_range")
                else:
                    _pr = _it.get("price_range")
                print(f"  🔎 [Magento] raw price_range sku={_it.get('sku')}: {_pr}")

        parsed, batch_products, seen_ids = {}, [], set()
        for it in items:
            try:
                res = _mage_parse_item(it, brand_name, domain)
                if not res or res[0]["sku"] in seen_ids:
                    continue
                pf, vs = res
                seen_ids.add(pf["sku"])
                parsed[pf["sku"]] = (pf, vs)
                cats = pf["cats"]
                category_raw = cats[-1] if cats else ""
                category_norm = normalize_category(f"{' '.join(cats)} {pf['name']}")
                batch_products.append({
                    "brand": brand_name, "external_id": pf["sku"], "name": pf["name"],
                    "category_raw": category_raw, "category_normalized": category_norm,
                    "gender": normalize_gender(cats, "", pf["name"]),
                    "sizes_available": [], "url": pf["url"], "image_url": pf["image"],
                    "last_seen_at": datetime.now(timezone.utc).isoformat(),
                    "is_active": True, "delisted_at": None,
                    "attributes_extracted": build_attributes_extracted(
                        brand_name, category_norm, category_raw, pf["name"]),
                })
            except Exception as e:
                print(f"  ⚠️ [Magento] Skipping item {it.get('sku')}: {e}")
                continue
        if not batch_products:
            page += 1
            continue

        product_upsert_rows = []
        for i in range(0, len(batch_products), 100):
            res_p = safe_db_execute(
                supabase.table("products").upsert(batch_products[i:i+100], on_conflict="brand,external_id"))
            if res_p and res_p.data:
                product_upsert_rows.extend(res_p.data)
        product_id_map = {r["external_id"]: r["id"] for r in product_upsert_rows}
        products_seen += len(batch_products)

        batch_variants, product_variant_tracking = [], {}
        for sku, (pf, vs) in parsed.items():
            db_pid = product_id_map.get(sku)
            if not db_pid:
                continue
            product_variant_tracking.setdefault(db_pid, [])
            if db_pid not in fop_done_ids:
                safe_db_execute(
                    supabase.table("products").update({"first_observed_price": min(v["price"] for v in vs)})
                    .eq("id", db_pid).is_("first_observed_price", "null"))
                fop_done_ids.add(db_pid)
            for v in vs:
                esku = f"{brand_name}_{v['sku']}"
                prev = prev_stock_state.get(esku)
                base = float(prev["first_observed_price"]) if (prev and prev.get("first_observed_price")) else v["price"]
                batch_variants.append({
                    "product_id": db_pid, "external_sku": esku, "color": v["color"], "size": v["size"],
                    "is_in_stock": v["in_stock"], "first_observed_price": base,
                    "last_updated_at": datetime.now(timezone.utc).isoformat(),
                    "_meta_price": v["price"], "_meta_compare": v["compare_at"], "_meta_baseline": base,
                    "_meta_size": v["size"], "_meta_color": v["color"], "_meta_available": v["in_stock"],
                })

        if batch_variants:
            rows_to_write, skipped_sku_to_id = apply_change_detection(batch_variants, prev_stock_state, brand_name)
            db_payload = [{**{k: v for k, v in r.items() if not k.startswith("_meta_")}, "delisted_at": None}
                          for r in rows_to_write]
            variant_upsert_rows = []
            for i in range(0, len(db_payload), 100):
                res_v = safe_db_execute(
                    supabase.table("product_variants").upsert(db_payload[i:i+100], on_conflict="external_sku"))
                if res_v and res_v.data:
                    variant_upsert_rows.extend(res_v.data)
            sku_to_id = {r["external_sku"]: r["id"] for r in variant_upsert_rows}
            sku_to_id.update({k: v for k, v in skipped_sku_to_id.items() if v is not None})
            for vr in batch_variants:
                vr["variant_db_id"] = sku_to_id.get(vr["external_sku"])
                product_variant_tracking[vr["product_id"]].append(vr)

            snap_rows = build_snapshot_rows(brand_name, product_variant_tracking, today, existing_snapshot_ids)
            if snap_rows:
                safe_db_execute(supabase.table("price_snapshots").insert(snap_rows))

            id_to_sku = {v: k for k, v in product_id_map.items()}
            for db_pid, records in product_variant_tracking.items():
                try:
                    if not records:
                        continue
                    sizes_in_stock = [r["_meta_size"] for r in records if r["_meta_available"] and r["_meta_size"]]
                    for rec in records:
                        prev_v = prev_stock_state.get(rec["external_sku"])
                        if prev_v:
                            detect_and_write_stockout(
                                supabase, rec["variant_db_id"], db_pid, brand_name,
                                rec["_meta_size"], rec["_meta_color"], prev_v["is_in_stock"],
                                rec["_meta_available"], rec["_meta_price"], rec["_meta_baseline"])
                    curr_price = product_repr_price(records)
                    v_base = product_repr_baseline(records)
                    if curr_price is None:
                        continue
                    last_p = prev_prices.get(db_pid)
                    if last_p is None:
                        prev_prices[db_pid] = curr_price
                    elif abs(last_p - curr_price) > 0.01:
                        direction = "down" if curr_price < last_p else "up"
                        price_changes += 1
                        if direction == "down" and v_base and curr_price < v_base:
                            pf = (parsed.get(id_to_sku.get(db_pid)) or (None,))[0]
                            if pf:
                                p_cat = normalize_category(f"{' '.join(pf['cats'])} {pf['name']}")
                                for sz in set(sizes_in_stock):
                                    find_and_alert_users(supabase, session, brand_name, p_cat, sz,
                                                         curr_price, pf["name"], pf["url"], v_base)
                        honest_disc = round(((v_base - curr_price) / v_base) * 100, 2) if (v_base and curr_price < v_base) else None
                        safe_db_execute(supabase.table("price_events").insert({
                            "product_id": db_pid, "brand": brand_name,
                            "price_before": last_p, "price_after": curr_price,
                            "compare_at_price": records[0].get("_meta_compare"),
                            "discount_pct": honest_disc, "direction": direction,
                            "sizes_in_stock": sizes_in_stock,
                            "recorded_at": datetime.now(timezone.utc).isoformat()}))
                        prev_prices[db_pid] = curr_price
                        sync_snapshot_price(supabase, db_pid, today, curr_price)
                except Exception as e:
                    print(f"  ⚠️ [Magento] Skipping product db_pid={db_pid} during detection: {e}")
                    continue

        print(f"  [Magento] Page {page}/{total_pages} — {len(batch_products)} products processed.")
        page += 1
    return products_seen, price_changes

# ── FX Rate (v14.29) ─────────────────────────────────────────────────────────
#
# One row per day recording the daily USD→EGP exchange rate. Used
# analytically to distinguish FX-driven repricing from genuine promotional
# markdowns. Fetched from frankfurter.app (free, open-source, no API key).
# Idempotent: if today's rate already exists, this is a no-op.

def fetch_and_store_fx_rate(supabase, session):
    """
    Fetch today's USD→EGP rate and store it. Runs once per scraper invocation
    (the __main__ block calls it before the brand loop). If today's row
    already exists (e.g. from an earlier run), this is a silent no-op.

    Uses api.frankfurter.dev (the CURRENT domain — frankfurter.app is the
    old/legacy domain and no longer the right one to call) — a free,
    open-source API that covers EGP as of v2 (confirmed live: a direct
    check of https://api.frankfurter.dev/v2/rate/USD/EGP returns a real
    rate; EGP was NOT in Frankfurter's v1/ECB-only currency list, which is
    what this code was originally written against).

    v14.39 FIX: this function had been silently failing on every run since
    it was written — HTTP 404 every time — for THREE compounding reasons,
    all now fixed:
      1. Wrong domain: was calling frankfurter.APP (legacy), not
         frankfurter.DEV (current). These are different domains.
      2. Wrong endpoint shape: was using v1-style query params
         (/latest?from=USD&to=EGP). The correct v2 endpoint for a single
         pair is path-based: /v2/rate/{base}/{quote}, i.e. /v2/rate/USD/EGP.
      3. Wrong response parsing: v1's shape is {"rates": {"EGP": ...}}.
         v2's actual shape (confirmed live) is flat:
         {"date":"...", "base":"USD", "quote":"EGP", "rate": 49.648} —
         there is no "rates" dict in v2's /rate response at all. Even with
         URL fixes 1 and 2 alone, this parsing line would have kept
         silently failing.
    Falls back gracefully on any failure so the scraper run continues
    regardless — unchanged from before.
    """
    today_str = str(date.today())
    try:
        existing = safe_db_execute(
            supabase.table("fx_rate")
            .select("id")
            .eq("rate_date", today_str)
            .limit(1)
        )
        if existing and existing.data:
            return  # already recorded today

        res = execute_with_retry(
            session.get,
            "https://api.frankfurter.dev/v2/rate/USD/EGP",
            max_retries=2, backoff=3, timeout=10,
            headers={"User-Agent": "Khabar-Scraper/1.0"}
        )
        if res.status_code != 200:
            print(f"  ⚠️ FX rate API returned HTTP {res.status_code}. Skipping.")
            return
        data = res.json()
        rate = data.get("rate")  # v2 /rate response is flat — no "rates" dict
        if not rate:
            print(f"  ⚠️ FX rate API did not return a rate. Response: {data}")
            return
        safe_db_execute(
            supabase.table("fx_rate").insert({
                "rate_date": today_str,
                "usd_egp":  float(rate),
                "source":   "frankfurter",
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            })
        )
        print(f"  💱 FX rate recorded: 1 USD = {rate} EGP ({today_str})")
    except Exception as e:
        print(f"  ⚠️ FX rate fetch failed (non-fatal): {e}")


# ── Best-Seller Rank (v14.29) ───────────────────────────────────────────────
#
# Shopify's public /collections/all/products.json endpoint supports
# ?sort_by=best-selling, which returns products ranked by the brand's own
# sales data. This is a DIRECT demand signal — the brand is literally
# telling us what sells most, for free, via a sort parameter.
#
# Capped at top 150 per brand. One request per brand (limit=250 covers it).
# Runs as a post-run pass, not inline with per-brand scraping, so it
# doesn't slow down the main pipeline or pollute retry logic.
#
# Only available for Shopify brands — LCW/DeFacto/WooCommerce don't have
# a public best-selling sort on their catalog APIs.

BESTSELLER_CAP = 150  # max rank to record per brand per day

def collect_bestseller_ranks(supabase, session):
    """
    For each Shopify brand, fetch the best-selling sort and record
    rank 1–BESTSELLER_CAP. Idempotent: if today's ranks already exist
    for a brand, that brand is skipped.
    """
    today_str = str(date.today())
    shopify_brands = [b for b in BRANDS if b["engine"] == "shopify"]
    total_recorded = 0
    blocked = 0

    for brand in shopify_brands:
        brand_name = brand["name"]
        domain     = brand["domain"]
        try:
            # Check if we already have today's ranks for this brand
            existing = safe_db_execute(
                supabase.table("bestseller_rank")
                .select("id")
                .eq("brand", brand_name)
                .eq("snapshot_date", today_str)
                .limit(1)
            )
            if existing and existing.data:
                continue  # already collected today

            url = f"https://{domain}/collections/all/products.json?sort_by=best-selling&limit={BESTSELLER_CAP}"
            # v14.63 FIX (HTTP 403): this pass runs AFTER the brand loop, when the
            # per-brand proxy override stack is empty, so every brand fell back to
            # the run's BASELINE tier (usually "direct" = GitHub datacenter IP).
            # Brands that only succeed in the main scrape via their own escalation
            # (proxy tier) therefore got 403 here. Now each brand cascades through
            # the tiers itself on 403/429/network failure, starting at the baseline.
            res, idx = None, _proxy_tier_state["idx"]
            while True:
                _proxy_tier_override_stack.append(idx)
                try:
                    bs_session = get_shopify_session(brand_name)
                    res = execute_with_retry(
                        bs_session.get, url, max_retries=2, backoff=3, timeout=30
                    )
                    failed = res.status_code in (403, 429)
                    if failed:
                        print(f"  ⚠️ [Bestseller] {brand_name}: HTTP {res.status_code} on tier "
                              f"'{PROXY_TIERS[idx]}' (server={res.headers.get('server')}, "
                              f"cf-mitigated={res.headers.get('cf-mitigated')}, "
                              f"body={res.text[:80]!r})")
                except Exception as e:
                    failed = True
                    res = None
                    print(f"  ⚠️ [Bestseller] {brand_name}: request failed on tier '{PROXY_TIERS[idx]}' ({e}).")
                finally:
                    _proxy_tier_override_stack.pop()
                if not failed:
                    break
                nxt = _next_tier_idx(idx, brand_name, "bestseller blocked")
                if nxt is None:
                    break
                idx = nxt
                time.sleep(random.uniform(2, 5))

            if res is None or res.status_code != 200:
                blocked += 1
                print(f"  ⚠️ [Bestseller] {brand_name}: gave up "
                      f"(HTTP {getattr(res, 'status_code', 'n/a')}) after all tiers. Skipping.")
                continue

            products = res.json().get("products", [])
            if not products:
                print(f"  ⚠️ [Bestseller] {brand_name}: empty response. Skipping.")
                continue

            # Map external_ids to product_ids in our DB. We need to look up
            # each product's DB id from its Shopify external_id.
            external_ids = [str(p["id"]) for p in products[:BESTSELLER_CAP]]

            # Fetch in batches of 100 (PostgREST .in_() has practical limits)
            db_id_map = {}
            for i in range(0, len(external_ids), 100):
                chunk_ids = external_ids[i:i+100]
                result = safe_db_execute(
                    supabase.table("products")
                    .select("id, external_id")
                    .eq("brand", brand_name)
                    .in_("external_id", chunk_ids)
                )
                if result and result.data:
                    for row in result.data:
                        db_id_map[row["external_id"]] = row["id"]

            # Build rank rows
            rank_rows = []
            now_iso = datetime.now(timezone.utc).isoformat()
            for rank_pos, p in enumerate(products[:BESTSELLER_CAP], start=1):
                ext_id = str(p["id"])
                db_pid = db_id_map.get(ext_id)
                if not db_pid:
                    continue  # product not in our DB (shouldn't happen, but safe)
                rank_rows.append({
                    "product_id":    db_pid,
                    "brand":         brand_name,
                    "rank":          rank_pos,
                    "snapshot_date": today_str,
                    "recorded_at":   now_iso,
                })

            # Insert in batches
            if rank_rows:
                for i in range(0, len(rank_rows), 100):
                    safe_db_execute(
                        supabase.table("bestseller_rank")
                        .insert(rank_rows[i:i+100])
                    )
                total_recorded += len(rank_rows)

            # Brief pause between brands (same pattern as main scraper)
            time.sleep(random.uniform(1, 3))

        except Exception as e:
            print(f"  ⚠️ [Bestseller] {brand_name}: unexpected error ({e}). Skipping.")
            continue

    if total_recorded:
        print(f"  🏆 Best-seller ranks recorded: {total_recorded} products across "
              f"{len(shopify_brands)} Shopify brands.")

    # v14.45 — a fleet-wide block is a different problem from one brand being
    # unreachable, and the old per-brand warnings hid that: nineteen identical
    # lines scrolled past and the run still ended with a green tick, so the
    # feed went silent for two days without anything surfacing it. If most of
    # the fleet is refusing at once, the cause is the connection, not the
    # brands, and this says so once and plainly.
    if blocked and blocked >= max(3, len(shopify_brands) // 2):
        print(f"  ⚠️  [Bestseller] {blocked}/{len(shopify_brands)} brands blocked (403/429) "
              f"on every proxy tier in the same run. That pattern means the requests are "
              f"being rate-limited by source IP, not by any individual store. "
              f"Check that DATAIMPULSE credentials are set and that these "
              f"brands are listed in DATAIMPULSE_PROXY_BRANDS.")


# ── Orchestrator ──────────────────────────────────────────────────────────────

def load_prev_state_direct(brand_name):
    """
    v14.37 EGRESS FIX — direct-Postgres replacement for the per-brand variant
    preload.

    WHY THIS EXISTS
    ---------------
    The preload in scrape_brand() was ~100% of this project's Supabase egress.
    Measured live at 454,160 variants: 110 MB of JSON per full catalog pass,
    run 3x/day for Shopify+DeFacto brands and 1x/day for LCW, so roughly
    292 MB/day ~= 8.8 GB/month against a 5 GB free-plan quota. Everything
    else in the stack -- signals, archive, bot, ad-hoc queries -- is rounding
    error next to it.

    The cost was never the ROWS, it was the TRANSPORT. PostgREST returns JSON,
    so each of the 454k rows repeats all eight column names as literal text and
    carries a nested {"products":{"brand":"..."}} object holding a value that
    is identical on every row (the query is already filtered to one brand).
    The same rows over the Postgres text protocol measure 20 MB instead of
    110 MB -- an 82% cut, about 1.6 GB/month.

    WHAT IT RETURNS
    ---------------
    Identical contract to the old block: (prev_stock_state, fop_done_ids).
    Only the three columns actually consumed downstream are selected --
    first_observed_price, is_in_stock, size -- plus product_id/external_sku
    for keying. `color` and `last_updated_at` were in the old SELECT but are
    never read off prev_stock_state anywhere in this file (verified: the only
    access patterns are .get(sku) followed by ["first_observed_price"],
    ["is_in_stock"] and .get("size")). Dropping them is pure savings.

    Returns None on any failure so the caller falls back to PostgREST rather
    than losing a scrape run.
    """
    if not KHABAR_DB_URL:
        return None

    conn = None
    try:
        conn = psycopg2.connect(KHABAR_DB_URL, connect_timeout=30, sslrootcert=CA_BUNDLE)
        conn.set_session(readonly=True)

        # Server-side (named) cursor: streams in itersize batches instead of
        # materialising the whole result set client-side. Keeps the GitHub
        # Actions runner's memory flat on LCW's 83k-variant catalog.
        cur = conn.cursor(name=f"prev_state_{brand_name}")
        cur.itersize = 5000
        cur.execute(
            """
            SELECT pv.product_id,
                   pv.external_sku,
                   pv.is_in_stock,
                   pv.size,
                   pv.first_observed_price,
                   pv.id,
                   pv.color,
                   pv.delisted_at
            FROM product_variants pv
            JOIN products p ON p.id = pv.product_id
            WHERE p.brand = %s
            """,
            (brand_name,),
        )

        prev_stock_state, fop_done_ids = {}, set()
        for product_id, external_sku, is_in_stock, size, fop, variant_id, color, delisted_at in cur:
            prev_stock_state[external_sku] = {
                "product_id":           product_id,
                "external_sku":         external_sku,
                "is_in_stock":          is_in_stock,
                "size":                 size,
                # psycopg2 maps numeric -> Decimal; the PostgREST path produced
                # float/str. Every consumer wraps this in float(), but cast here
                # anyway so the in-memory types match the old path exactly.
                "first_observed_price": float(fop) if fop is not None else None,
                # v14.23: these three added for change-detection (write-skip).
                # variant_id lets a SKIPPED row still resolve its DB id for
                # stockout detection without the upsert round-trip. color and
                # delisted_at are compared to decide whether a write is needed —
                # a variant coming back from delisted (delisted_at was set, now
                # should be NULL) MUST always be written to clear the flag, which
                # is the known delisted_at-never-cleared bug.
                "variant_id":           variant_id,
                "color":                color,
                "delisted_at":          delisted_at,
            }
            if product_id:
                fop_done_ids.add(product_id)

        cur.close()
        return prev_stock_state, fop_done_ids

    except Exception as e:
        print(f"  \u26a0\ufe0f Direct preload failed for {brand_name} ({e}) "
              f"\u2014 falling back to PostgREST.")
        return None
    finally:
        if conn:
            try: conn.close()
            except Exception: pass


def _run_brand_with_proxy_cascade(brand_name, domain, engine):
    """
    v14.57: EVERY Shopify/WooCommerce brand gets its own escalation attempts
    now, not just the first. Each brand starts at the current baseline tier;
    if it scans 0 products, it retries at progressively higher tiers ON ITS
    OWN via a stacked override (_proxy_tier_override_stack) — this does NOT
    change what any other brand uses, so one individually-blocked brand
    can't push the whole run onto a proxy the rest of the pool doesn't need.

    Exception: the very FIRST Shopify/Woo brand of the run is the canary. If
    IT needs to escalate, that's read as "the runner's IP is blocked" rather
    than "this one domain is blocked" — so its result gets promoted to the
    new BASELINE for every brand after it, avoiding N more brands each
    having to independently discover and re-fail on "direct" before
    escalating themselves.
    """
    # v14.7x: "defacto" added. It used to bypass the cascade and always go
    # direct from the GitHub runner IP, so when DeFacto began returning empty
    # 200s (2026-10-16) there was no escalation path at all. scrape_brand()
    # already builds its session via get_shopify_session(), which honours the
    # tier override, so including it here is all that is needed.
    if engine not in ("shopify", "woocommerce", "defacto"):
        return scrape_brand(brand_name, domain)

    is_canary = not _proxy_canary_done["done"]
    _proxy_canary_done["done"] = True

    local_idx = _proxy_tier_state["idx"]   # start at current baseline
    _proxy_tier_override_stack.append(local_idx)
    try:
        seen, changes = scrape_brand(brand_name, domain)
        while seen == 0:
            reason = "0 products on previous tier" + (" [canary]" if is_canary else "")
            next_idx = _next_tier_idx(local_idx, brand_name, reason)
            if next_idx is None:
                break
            local_idx = next_idx
            _proxy_tier_override_stack[-1] = local_idx
            seen, changes = scrape_brand(brand_name, domain)

        # The canary baseline promotion below must only ever reflect the
        # 0-products case (read as "the runner's IP is blocked"). A mid-
        # catalogue failure is a per-domain problem, so it escalates this
        # brand alone and never moves the baseline for everyone else.
        baseline_idx = local_idx

        # v14.7x: PARTIAL-SCRAPE ESCALATION. Seen 2026-11-06 in the live log:
        # "dalydress: PARTIAL SCRAPE -- HTTP 403 on page 6 after full retry
        # budget" (Cloudflare challenging the direct runner connection after
        # five pages). The loop above only escalates on 0 products, and
        # dalydress had already scanned 1,250, so it never left 'direct' and
        # the other 4,500 rows were simply not collected. Same story for
        # andora/khotwh/tomato/tie_house/ravin/town_team from 11-04 onward
        # (rows stopping at page multiples of 250). Now: if scrape_shopify
        # reports it died on a page, retry on the next tier, resuming from
        # that page so the proxy only carries the pages still missing.
        while engine == "shopify" and brand_name in _shopify_partial:
            fail_page = _shopify_partial[brand_name]
            next_idx = _next_tier_idx(
                local_idx, brand_name, f"partial scrape, failed on page {fail_page}")
            if next_idx is None:
                print(f"  🛑 [{brand_name}] still failing on page {fail_page} at the top "
                      f"proxy tier — leaving it partial.")
                break
            local_idx = next_idx
            _proxy_tier_override_stack[-1] = local_idx
            _shopify_resume[brand_name] = fail_page
            _shopify_partial.pop(brand_name, None)   # a retry that dies before reaching
            # scrape_shopify must not leave the old failure flag behind
            s2, c2 = scrape_brand(brand_name, domain)
            _shopify_resume.pop(brand_name, None)
            seen += s2
            changes += c2

        # v14.7x: SILENT-TRUNCATION CHECK (see _suspect_truncation). Runs only
        # for a scrape that ended on an apparently clean empty page.
        while engine == "shopify" and brand_name not in _shopify_partial:
            tail = _shopify_tail.pop(brand_name, None)
            if not tail:
                break
            reasons = _suspect_truncation(seen, tail["last_page_len"], tail.get("expected"))
            if not reasons:
                break
            print(f"  🔍 [{brand_name}] truncation suspected: " + "; ".join(reasons))
            verdict, probe_idx = None, local_idx
            while verdict is None and probe_idx < len(PROXY_TIERS) - 1:
                probe_idx += 1
                kind, info = _shopify_probe_page(brand_name, domain, tail["next_page"], probe_idx)
                print(f"  🔍 [{brand_name}] second-route probe of page {tail['next_page']} via "
                      f"'{PROXY_TIERS[probe_idx]}': {kind}" + (f" ({info})" if info else ""))
                if kind in ("products", "empty"):
                    verdict = (kind, probe_idx)
            if verdict is None:
                print(f"  ⚠️ [{brand_name}] could not verify on any higher tier — "
                      f"treating this run as UNVERIFIED (possibly incomplete).")
                break
            kind, probe_idx = verdict
            if kind == "empty":
                print(f"  ✅ [{brand_name}] two routes agree the catalogue ends at page "
                      f"{tail['next_page']} — treating the shortfall as genuine.")
                break
            print(f"  🛑 [{brand_name}] block proven: page {tail['next_page']} has products on "
                  f"'{PROXY_TIERS[probe_idx]}' but came back empty on '{PROXY_TIERS[local_idx]}'. "
                  f"Resuming there.")
            local_idx = probe_idx
            _proxy_tier_override_stack[-1] = local_idx
            _shopify_resume[brand_name] = tail["next_page"]
            s2, c2 = scrape_brand(brand_name, domain)
            _shopify_resume.pop(brand_name, None)
            seen += s2
            changes += c2
    finally:
        _proxy_tier_override_stack.pop()
        _shopify_resume.pop(brand_name, None)

    if is_canary and baseline_idx > _proxy_tier_state["idx"]:
        local_idx = baseline_idx
        _proxy_tier_state["idx"] = local_idx
        print(f"  [Proxy cascade] Canary escalation -> baseline tier is now "
              f"'{PROXY_TIERS[local_idx]}' for every brand this run.")
    elif local_idx > _proxy_tier_state["idx"]:
        status = ("still PARTIAL at top tier" if brand_name in _shopify_partial
                  else "recovered" if seen > 0 else "still 0 products at top tier")
        print(f"  [Proxy cascade] [{brand_name}] used '{PROXY_TIERS[local_idx]}' for "
              f"itself only ({status}) — baseline stays '{_proxy_tier_name()}' for the rest of the run.")

    return seen, changes

def scrape_brand(brand_name, domain):
    """
    v14.20: now returns (seen, changes) instead of just changes.

    WHY: the old single-value return made "0 price changes because nothing
    moved" indistinguishable from "0 price changes because the whole scrape
    failed at page 1" (e.g. Carina returning 0/0 after a 503 on the very
    first request). The caller needs `seen` to tell a healthy quiet day
    apart from a brand that needs a retry pass. `changes` is unchanged in
    meaning.
    """
    try:
        supabase     = create_client(SUPABASE_URL, SUPABASE_KEY)
        brand_config = next(b for b in BRANDS if b["name"] == brand_name)
        if brand_config["engine"] == "lcw_proxy":
            # v14.40: get_lcw_session() now returns (session, country). The
            # country is stashed on the session so scrape_lcw knows which
            # pool it started in and can rotate AWAY from it on failure.
            session, _lcw_country = get_lcw_session()
            session._khabar_country = _lcw_country
        else:
            session = get_shopify_session(brand_name)
    except Exception as e:
        print(f"❌ Initialization failed for {brand_name}: {e}")
        return 0, 0

    today = date.today()
    print(f"\n{'─'*55}\n▶  {brand_name.upper()}  —  {domain}\n{'─'*55}")
    try:
        # Skip the homepage pre-flight for API-based engines. Their root URLs
        # are often the gateway where bot protection lives (CDN challenges, etc.),
        # while their JSON APIs sit on a different code path that we exercise
        # directly. The engine itself will surface a clear error if the API is
        # genuinely unreachable. Mobaco's WordPress homepage was rejecting the
        # bare "Mozilla/5.0" UA we used here, blocking the whole brand from running.
        if brand_config["engine"] not in ("lcw_proxy", "defacto", "woocommerce", "magento_gql"):
            if not check_domain(session, domain):
                print(f"  ⚠️ Domain {domain} unreachable. Skipping.")
                return 0, 0

        # This single paginated read is the biggest egress line item, so as of
        # v14.17 it does DOUBLE duty:
        #   prev_stock_state — per-SKU stock/baseline for change & stockout detection
        #   fop_done_ids     — the set of product_ids already present in the DB
        #
        # fop_done_ids replaces the old load_products_with_fop() call, which was a
        # SEPARATE full-catalog read of the products table per brand per run. A
        # product that already has a variant row here has been scraped before, so
        # its products.first_observed_price was set on first sighting — making
        # membership in this set a safe "already seeded" signal. The DB keeps its
        # `WHERE first_observed_price IS NULL` guard, so the honest baseline can
        # never be overwritten even in an edge case. product_id was added to the
        # SELECT purely to make this derivation possible (one extra small column
        # vs. an entire second catalog read — a clear net egress win).
        # v14.37 EGRESS FIX: prefer the direct-Postgres loader (20 MB/pass vs
        # 110 MB/pass over PostgREST -- see load_prev_state_direct docstring).
        # Falls back to the original PostgREST pagination below if
        # SUPABASE_DB_URL is unset or the direct connection fails, so a missing
        # secret or a transient fault degrades to the old behaviour instead of
        # losing the run.
        _direct = load_prev_state_direct(brand_name)
        if _direct is not None:
            prev_stock_state, fop_done_ids = _direct
            print(f"  \U0001f4c9 Preloaded {len(prev_stock_state):,} variants via direct connection.")
        else:
            all_variant_rows, offset = [], 0
            while True:
                chunk = safe_db_execute(
                    supabase.table("product_variants")
                    .select("product_id, external_sku, is_in_stock, size, color, first_observed_price, last_updated_at, products!inner(brand)")
                    .eq("products.brand", brand_name)
                    .range(offset, offset + 999)
                )
                rows = chunk.data if (chunk and chunk.data) else []
                all_variant_rows.extend(rows)
                if len(rows) < 1000: break
                offset += 1000
            prev_stock_state = {row["external_sku"]: row for row in all_variant_rows}
            fop_done_ids     = {row["product_id"] for row in all_variant_rows if row.get("product_id")}

        if brand_config["engine"] == "shopify":
            seen, changes = scrape_shopify(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids)
        elif brand_config["engine"] == "lcw_proxy":
            if not DATAIMPULSE_CONFIGURED:
                print("  ⚠️ DATAIMPULSE credentials not set. Skipping LCW.")
                seen, changes = 0, 0
            else:
                seen, changes = scrape_lcw(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids)
        elif brand_config["engine"] == "defacto":
            seen, changes = scrape_defacto(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids)
        elif brand_config["engine"] == "woocommerce":
            seen, changes = scrape_woocommerce(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids)
        elif brand_config["engine"] == "magento_gql":
            seen, changes = scrape_magento(supabase, session, brand_name, domain, today, prev_stock_state, fop_done_ids)
        else:
            seen, changes = 0, 0

        print(f"\n  ✅ {brand_name}: {seen} products scanned, {changes} price changes recorded.")
        return seen, changes
    except Exception as e:
        print(f"\n  🚨 CRITICAL FAILURE in {brand_name.upper()} pipeline: {e}")
        print(f"  ⚠️ Quarantining {brand_name} fault. Moving safely to next brand.")
        return 0, 0


if __name__ == "__main__":
    # SCRAPE_TARGET controls which brands this run processes.
    SCRAPE_TARGET = os.environ.get("SCRAPE_TARGET", "all").lower()
    if SCRAPE_TARGET == "shopify":
        active_brands = [b for b in BRANDS if b["engine"] in ("shopify", "defacto")]
    elif SCRAPE_TARGET == "lcw":
        active_brands = [b for b in BRANDS if b["engine"] == "lcw_proxy"]
    elif SCRAPE_TARGET == "defacto":
        active_brands = [b for b in BRANDS if b["engine"] == "defacto"]
    elif SCRAPE_TARGET in ("woo", "woocommerce"):
        active_brands = [b for b in BRANDS if b["engine"] in ("woocommerce", "magento_gql")]
    elif SCRAPE_TARGET == "woo_fast":
        # v14.66: Mobaco + Rojada run 3x/day like Shopify; Coup stays at 1x/day
        # until its proxy-dependent bulk fetch has proven stable over more runs
        # (see scraper_woo.yml for the schedule -> target routing).
        active_brands = [b for b in BRANDS if b["engine"] in ("woocommerce", "magento_gql") and b["name"] != "coup"]
    elif SCRAPE_TARGET in {b["name"] for b in BRANDS}:
        # single-brand isolation: SCRAPE_TARGET=<brand name> runs just that one.
        # Lets a newly-added brand (e.g. rojada) be validated on its own before
        # joining the shared run, without scraping every brand on its engine.
        active_brands = [b for b in BRANDS if b["name"] == SCRAPE_TARGET]
    else:
        active_brands = BRANDS
    print(f"🚀 Khabar Scraper starting... target={SCRAPE_TARGET} ({len(active_brands)} brands)")
    _cascade_brands = [b["name"] for b in active_brands if b["engine"] in ("shopify", "woocommerce")]
    if _cascade_brands:
        print(f"  [Proxy cascade] {len(_cascade_brands)} Shopify/Woo brand(s) start on baseline tier "
              f"'{PROXY_TIERS[0]}'. First brand ({_cascade_brands[0]}) is the canary — its escalation "
              f"(if any) sets the baseline for everyone else; every OTHER brand that scans 0 products "
              f"escalates for itself only, through {PROXY_TIERS[1:]}. "
              f"DataImpulse configured: {DATAIMPULSE_CONFIGURED}"
              + (f", Decodo enabled+configured: {DECODO_CONFIGURED}." if DECODO_ENABLED else ", Decodo: dropped."))
    if any(b["engine"] == "lcw_proxy" for b in active_brands):
        print(f"  [DataImpulse] Proxy configured: {DATAIMPULSE_CONFIGURED} (LCW only)")
    startup_jitter = random.uniform(0, 30)
    print(f"  Startup jitter: {startup_jitter:.1f}s")
    time.sleep(startup_jitter)

    # v14.29: record today's USD→EGP rate (once per run, idempotent).
    # Runs on every target — FX context is useful regardless of which
    # brands this particular run processes.
    try:
        _fx_sb = create_client(SUPABASE_URL, SUPABASE_KEY)
        _fx_session = get_resilient_session()
        fetch_and_store_fx_rate(_fx_sb, _fx_session)
    except Exception as e:
        print(f"  ⚠️ FX rate step failed (non-fatal): {e}")

    # NOTE: the price_events purge and stale-product/variant delisting that
    # used to run here (gated on SCRAPE_TARGET == "lcw") were moved to
    # housekeeping.py, its own weekly workflow. Two reasons: (1) this block
    # deleted price_events with no archive step first — the same mistake
    # already caught and fixed for price_snapshots; (2) tying maintenance
    # to the LCW run meant it silently didn't happen whenever LCW failed,
    # which is often. housekeeping.py archives-then-deletes on its own
    # schedule regardless of any scraper's daily luck.

    # v14.20: run each brand, track (seen, changes) per brand, and add two
    # defenses against the rate-limiting pattern seen in a real run where
    # Carina, 2S Egypt, Andora, Cizaro, and Mobaco all failed with 503/429
    # in the SAME run — different domains/platforms, so the common factor
    # was the runner's IP getting rate-limited by a burst of back-to-back
    # automated requests, not five independent site outages.
    #
    #   1. A small randomized pause BETWEEN brands (not just within a brand's
    #      own pagination loop) — spreads out the burst across the whole run
    #      instead of hammering one storefront, finishing instantly, then
    #      immediately hammering the next.
    #   2. An END-OF-RUN RETRY PASS: any brand that scanned 0 products (the
    #      real failure signal — see scrape_brand's v14.20 changelog for why
    #      this is now returned separately from `changes`) gets one more
    #      attempt AFTER every other brand has run. By then, several minutes
    #      have passed and whatever rate limit triggered the failure has
    #      almost certainly cleared — "all brands have had a chance to cool
    #      down" is the whole point, rather than retrying immediately while
    #      the same block is probably still active.
    brand_results = {}   # brand_name -> (seen, changes)
    failed_brands = []   # brands that scanned 0 products on the first pass

    for i, b in enumerate(active_brands):
        seen, changes = _run_brand_with_proxy_cascade(b["name"], b["domain"], b["engine"])
        if b["engine"] == "lcw_proxy" and _lcw_noop_today["flag"]:
            print(f"  [{b['name']}] Checkpoint no-op (day already complete) — "
                  f"not counted toward the empty-run guard.")
        else:
            brand_results[b["name"]] = (seen, changes)
            if seen == 0:
                failed_brands.append(b)
        if i < len(active_brands) - 1:
            pause = random.uniform(8, 20)
            print(f"  Pausing {pause:.1f}s before next brand...")
            time.sleep(pause)

    if failed_brands:
        print(f"\n{'═'*55}")
        print(f"  🔁 RETRY PASS — {len(failed_brands)} brand(s) scanned 0 products on "
              f"the first attempt: {', '.join(b['name'] for b in failed_brands)}")
        print(f"  Waiting 90s for any rate-limit window to clear before retrying...")
        print(f"{'═'*55}")
        time.sleep(90)
        for i, b in enumerate(failed_brands):
            seen, changes = scrape_brand(b["name"], b["domain"])
            if seen > 0:
                print(f"  ✅ Retry succeeded for {b['name']}: {seen} products scanned.")
            else:
                print(f"  ⚠️ Retry still failed for {b['name']} — leaving for the next "
                      f"scheduled run rather than retrying indefinitely.")
            brand_results[b["name"]] = (seen, changes)
            if i < len(failed_brands) - 1:
                pause = random.uniform(8, 20)
                time.sleep(pause)

    total = sum(changes for seen, changes in brand_results.values())

    try:
        _sb2 = create_client(SUPABASE_URL, SUPABASE_KEY)
        flash_cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        downs = safe_db_execute(
            _sb2.table("price_events")
            .select("id, product_id, price_after, recorded_at")
            .eq("direction", "down")
            .eq("is_flash_sale", False)
            .gt("recorded_at", flash_cutoff)
        )
        if downs and downs.data:
            flash_count = 0
            for d in downs.data:
                upper_bound = (datetime.fromisoformat(d["recorded_at"]) + timedelta(hours=24)).isoformat()
                revert = safe_db_execute(
                    _sb2.table("price_events")
                    .select("id")
                    .eq("product_id", d["product_id"])
                    .eq("direction", "up")
                    .gt("recorded_at", d["recorded_at"])
                    .lt("recorded_at", upper_bound)
                    .limit(1)
                )
                if revert and revert.data:
                    safe_db_execute(
                        _sb2.table("price_events")
                        .update({"is_flash_sale": True})
                        .eq("id", d["id"])
                    )
                    flash_count += 1
            if flash_count:
                print(f"  ⚡ Detected {flash_count} flash sale events (L1·02).")

        oldest_snap = safe_db_execute(
            _sb2.table("price_snapshots")
            .select("snapshot_date")
            .order("snapshot_date", desc=False)
            .limit(1)
        )
        if oldest_snap and oldest_snap.data:
            first_date = oldest_snap.data[0]["snapshot_date"]
            days_of_data = (date.today() - date.fromisoformat(str(first_date))).days
            if days_of_data >= 30:
                stat_cutoff = (datetime.now(timezone.utc) - timedelta(hours=8)).isoformat()
                recent_events = safe_db_execute(
                    _sb2.table("price_events")
                    .select("id, product_id, price_after")
                    .eq("is_statistical_deal", False)
                    .eq("direction", "down")
                    .gt("recorded_at", stat_cutoff)
                )
                if recent_events and recent_events.data:
                    stat_count = 0
                    for ev in recent_events.data:
                        thirty_ago = str(date.today() - timedelta(days=30))
                        history = safe_db_execute(
                            _sb2.table("price_snapshots")
                            .select("price")
                            .eq("product_id", ev["product_id"])
                            .gte("snapshot_date", thirty_ago)
                            .order("snapshot_date", desc=False)
                        )
                        if history and history.data and len(history.data) >= 10:
                            prices = sorted(float(r["price"]) for r in history.data)
                            q1 = prices[len(prices) // 4]
                            q3 = prices[3 * len(prices) // 4]
                            iqr = q3 - q1
                            threshold = q1 - 1.5 * iqr
                            if float(ev["price_after"]) < threshold:
                                safe_db_execute(
                                    _sb2.table("price_events")
                                    .update({"is_statistical_deal": True})
                                    .eq("id", ev["id"])
                                )
                                stat_count += 1
                    if stat_count:
                        print(f"  📊 Detected {stat_count} statistical deal events (L1·07).")
    except Exception as e:
        print(f"  ⚠️ Post-run intelligence detection error: {e}")

    # v14.29: collect best-seller ranks for Shopify brands (post-run pass).
    # Only runs on targets that include Shopify brands, and only once daily
    # (idempotent — skips brands that already have today's ranks).
    if SCRAPE_TARGET in ("shopify", "all"):
        try:
            print(f"\n{'═'*55}")
            print(f"  🏆 BEST-SELLER RANK COLLECTION")
            print(f"{'═'*55}")
            _bs_sb = create_client(SUPABASE_URL, SUPABASE_KEY)
            _bs_session = get_resilient_session()
            collect_bestseller_ranks(_bs_sb, _bs_session)
        except Exception as e:
            print(f"  ⚠️ Best-seller rank collection failed (non-fatal): {e}")

    print(f"\n🏁 All done. Total price changes this run: {total}")

    # v14.80: PARTIAL-RUN ALERT. The empty-run guard below only fires on brands that scanned
    # ZERO products. A brand cut off mid-catalogue after the whole ladder (direct, then
    # DataImpulse) still finishes "green". Surface those: any entry left in _shopify_partial
    # is a brand that failed on a page and was NOT recovered. Alert only (no exit code change),
    # so a red run keeps meaning "the scraper itself broke".
    _still_partial = sorted(_shopify_partial.items())
    if _still_partial:
        _pmsg = (f"⚠️ Khabar scraper: {len(_still_partial)} brand(s) still PARTIAL after all proxy tiers: "
                 + ", ".join(f"{b} (stopped at page {p}, {_shopify_partial_reason.get(b, 'unknown')})"
                             for b, p in _still_partial))
        print(f"\n{_pmsg}")
        if len(_still_partial) >= int(os.environ.get("PARTIAL_ALERT_BRANDS") or "2"):
            _ops = os.environ.get("OPS_TELEGRAM_CHAT_ID")
            if _ops:
                try:
                    send_telegram(get_resilient_session(), _ops, _pmsg)
                except Exception as e:
                    print(f"  ⚠️ partial-run alert send failed: {e}")

    # v14.50: empty-run guard. A flaky proxy can silently zero out most brands
    # and still exit green — that is how a transient blip became a multi-day
    # blackout caught only by the weekly health check. Fail loudly (non-zero
    # exit -> red Actions run + GitHub email) and ping the ops chat when too
    # many brands scanned 0 products, so failures surface in minutes. Failed
    # brands are already deferred to the next scheduled run, so this alerts
    # without losing anything. Threshold tunable via ZERO_ALERT_FRACTION.
    zeroed = sorted(n for n, (seen, _) in brand_results.items() if seen == 0)
    denom = max(len(brand_results), 1)
    frac = float(os.environ.get("ZERO_ALERT_FRACTION") or "0.4")
    # v14.58 fix: the old `max(3, ...)` floor made this guard structurally
    # unable to fire on any run with fewer than 3 brands — e.g. the LCW-only
    # run (denom=1) could scan 0/1 forever and never cross a threshold that
    # bottoms out at 3. Capping at `denom` restores the intent: for a big
    # multi-brand run, 1-2 sporadic failures still stay quiet (noise
    # tolerance preserved); for a small run, ANY brand zeroing out is 100%
    # of that run and now correctly alerts.
    threshold = min(denom, max(3, int(denom * frac + 0.999)))
    if len(zeroed) >= threshold:
        msg = (f"🚨 Khabar scraper: {len(zeroed)}/{denom} brands scanned 0 products "
               f"this run (threshold {threshold}). Likely the DataImpulse EG proxy "
               f"path. Zeroed: {', '.join(zeroed)}")
        print(f"\n{msg}")
        ops_chat = os.environ.get("OPS_TELEGRAM_CHAT_ID")
        if ops_chat:
            try:
                send_telegram(get_resilient_session(), ops_chat, msg)
            except Exception as e:
                print(f"  ⚠️ ops alert send failed: {e}")
        sys.exit(1)
