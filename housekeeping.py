# ═══════════════════════════════════════════════════════
# KHABAR — Housekeeping (weekly maintenance, own workflow)
# ═══════════════════════════════════════════════════════
# Runs as its OWN scheduled job — Mondays 05:00 UTC, after the rollup
# (03:00) and the price_snapshots cold archive (04:00). Fully independent
# of scraper.py: a scraper failure never blocks maintenance again, and a
# maintenance failure never blocks tomorrow's scrape.
#
# WHY THIS FILE EXISTS
#   Maintenance chores used to live inside scraper.py, gated on the LCW
#   workflow — the least reliable scraper in the fleet. Worse, the
#   price_events purge there deleted WITHOUT archiving first, the exact
#   mistake already caught and removed once for price_snapshots. This file
#   rescues all of it and applies the proven export → upload → VERIFY →
#   delete gate from archive.py to every table that grows forever.
#
# WHAT THIS DOES, IN ORDER (each task independent — one failing
# does not stop the others):
#   1. stockout_events          — archive rows older than 60 days to R2,
#                                 verify readback, then delete from Supabase
#   2. price_events             — same, older than 30 days (replaces the
#                                 naked un-archived delete in scraper.py)
#   3. weekly_product_summary   — same, week_start older than 12 weeks.
#                                 The rollup was designed as "tiny, lives
#                                 forever" at 6 brands; at 19 brands it
#                                 grows ~7MB/week and must age out too.
#   4. stale-product delisting  — mark products/variants not seen in 14
#                                 days as delisted (state maintenance,
#                                 moved verbatim from scraper.py, no
#                                 longer hostage to the LCW workflow)
#   5. weekly_variant_exception — same, week_start older than 12 weeks.
#                                 Same shape and growth pattern as
#                                 weekly_product_summary (Task 3) — one row
#                                 per variant per week — and was missed when
#                                 Task 3 was added. Self-contained (already
#                                 carries size/color/price), no join needed.
#
# NOTHING here touches price_snapshots (archive.py owns that), and NOTHING
# touches products/product_variants rows themselves beyond flipping their
# is_active/delisted flags — first_observed_price and all baselines are
# untouched by design.
#
# File naming: one file per calendar day (stockout_events, price_events) or
# per ISO week (weekly_product_summary, weekly_variant_exception,
# weekly_bestseller_summary) — {table}/YYYY-MM-DD.parquet — merged into on
# repeat touches, never overwritten. Same pattern as archive.py's
# price_snapshots. (Earlier versions wrote one {min_date}_to_{max_date} file
# per run instead; r2_housekeeping_repartition.py is the one-time migration
# that brought already-archived history into this same layout.)
# ═══════════════════════════════════════════════════════

import io
import os
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import boto3
import pyarrow as pa
import pyarrow.parquet as pq
from khabar_db import create_client

sys.stdout.reconfigure(line_buffering=True)

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]

R2_ACCESS_KEY_ID     = os.environ["R2_ACCESS_KEY_ID"]
R2_SECRET_ACCESS_KEY = os.environ["R2_SECRET_ACCESS_KEY"]
R2_ACCOUNT_ID        = os.environ["R2_ACCOUNT_ID"]
R2_BUCKET_NAME       = os.environ["R2_BUCKET_NAME"]
R2_ENDPOINT_URL      = f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"

# Hot-window thresholds. Overridable per manual run (see housekeeping.yml),
# scheduled runs always use these defaults.
STOCKOUT_DAYS = int(os.environ.get("HK_STOCKOUT_DAYS_OVERRIDE", "21"))
PRICE_EVENT_DAYS = int(os.environ.get("HK_PRICE_EVENT_DAYS_OVERRIDE", "30"))
WEEKLY_SUMMARY_WEEKS = int(os.environ.get("HK_WEEKLY_SUMMARY_WEEKS_OVERRIDE", "4"))
WEEKLY_VARIANT_EXCEPTION_WEEKS = int(os.environ.get("HK_WEEKLY_VARIANT_EXCEPTION_WEEKS_OVERRIDE", "4"))
WEEKLY_BESTSELLER_WEEKS = int(os.environ.get("HK_WEEKLY_BESTSELLER_WEEKS_OVERRIDE", "4"))
STALE_PRODUCT_DAYS = 14  # matches the scraper's original behaviour exactly

DRY_RUN = os.environ.get("HK_DRY_RUN", "false").lower() == "true"
# When true: every archive task runs its full export → upload → verify
# pipeline against real data, but the final delete is replaced with a
# print. The delisting task (state flags, not deletion) is SKIPPED
# entirely in dry-run mode — there is no safe "pretend" version of an
# UPDATE, so it simply reports what it would have flagged.

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

r2 = boto3.client(
    "s3",
    endpoint_url=R2_ENDPOINT_URL,
    aws_access_key_id=R2_ACCESS_KEY_ID,
    aws_secret_access_key=R2_SECRET_ACCESS_KEY,
    region_name="auto",
)

failures = []  # collected per-task; job exits non-zero if any task failed


def safe_db_execute(query, retries=3, delay=2):
    """Same resilience pattern as scraper.py / archive.py."""
    for attempt in range(retries):
        try:
            return query.execute()
        except Exception as e:
            if attempt == retries - 1:
                print(f"  ❌ Supabase call permanently failed: {e}")
                return None
            print(f"  ⚠️ Supabase call failed, retrying in {delay}s... ({attempt+1}/{retries}): {e}")
            time.sleep(delay)
            delay *= 2


def fetch_all(table, columns, filter_col, cutoff_value):
    """Paginated fetch of every row where filter_col < cutoff_value.
    PostgREST silently caps at 1000 rows — same trap documented in
    archive.py and scraper.py, same .range() loop fix."""
    all_rows, offset = [], 0
    while True:
        chunk = safe_db_execute(
            supabase.table(table)
            .select(columns)
            .lt(filter_col, cutoff_value)
            .range(offset, offset + 999)
        )
        rows = (chunk.data or []) if chunk else []
        all_rows.extend(rows)
        if len(rows) < 1000:
            break
        offset += 1000
    return all_rows


def fetch_product_context(product_ids):
    """Dimension columns to flatten exports with — only for the products
    actually referenced, chunked to keep .in_() lists comfortable."""
    ctx = {}
    ids = [p for p in set(product_ids) if p is not None]
    for i in range(0, len(ids), 500):
        res = safe_db_execute(
            supabase.table("products")
            .select("id, name, category_normalized, gender")
            .in_("id", ids[i:i + 500])
        )
        for r in (res.data or []) if res else []:
            ctx[r["id"]] = r
    return ctx


def write_parquet(rows):
    table = pa.Table.from_pylist(rows)
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="zstd")
    return buf


def r2_object_exists(object_key):
    """True if this day/week's Parquet file is already in the bucket."""
    try:
        r2.head_object(Bucket=R2_BUCKET_NAME, Key=object_key)
        return True
    except Exception:
        return False


def read_existing_rows(object_key):
    """
    Pull back the rows already stored in a day/week's file, as plain dicts.
    Used to MERGE rather than overwrite: a day/week can legitimately be
    touched by more than one run (a partial failure, a re-run, or the first
    run after a backlog sweep). Overwriting would silently drop whatever was
    already archived for that partition — merging cannot. Same pattern as
    archive.py's price_snapshots handling.
    """
    response = r2.get_object(Bucket=R2_BUCKET_NAME, Key=object_key)
    table = pq.read_table(io.BytesIO(response["Body"].read()))
    return table.to_pylist()


def verify_upload(object_key, expected_row_count):
    """THE GATE — identical philosophy to archive.py: download the file
    BACK from R2 and count actual rows. Exceptions = failed gate."""
    try:
        response = r2.get_object(Bucket=R2_BUCKET_NAME, Key=object_key)
        downloaded = response["Body"].read()
        table = pq.read_table(io.BytesIO(downloaded))
        if table.num_rows != expected_row_count:
            print(f"  ❌ GATE FAILED: expected {expected_row_count} rows, "
                  f"R2 file has {table.num_rows}. Nothing will be deleted.")
            return False
        print(f"  ✅ GATE PASSED: {table.num_rows} rows confirmed in R2.")
        return True
    except Exception as e:
        print(f"  ❌ GATE FAILED with exception: {e}. Nothing will be deleted.")
        return False


def delete_by_ids(table, ids):
    """Delete archived rows by primary key, chunked."""
    deleted = 0
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        res = safe_db_execute(supabase.table(table).delete().in_("id", chunk))
        if res is None:
            print(f"  ⚠️ Delete chunk failed for {table} at offset {i} — "
                  f"those rows stay hot and will be re-archived next run "
                  f"(the file name will differ; contents overlap is harmless).")
            continue
        deleted += len(chunk)
    return deleted


def archive_table(label, table, columns, filter_col, cutoff_value,
                  date_field, id_field, flatten_fn=None):
    """
    The whole export → partition → merge → verify → delete pipeline for one
    table. Writes ONE FILE PER CALENDAR DAY (recorded_at-based tables) or
    PER ISO WEEK (the week_start-based weekly_* tables) — never one lumped
    file per run — mirroring archive.py's price_snapshots pattern exactly.

    A day/week can legitimately be touched by more than one run (a partial
    failure, a re-run, or the first run after a backlog sweep), so an
    existing partition file is always MERGED into — read back, de-duped on
    id_field, rewritten — never overwritten. Blindly overwriting would
    silently destroy already-archived rows.

    The verify-before-delete gate is PER PARTITION: a failure on one
    day/week leaves only that day/week's rows in Supabase for the next run,
    without blocking the partitions that did succeed.

    id_field: the archived column name to keep the source row's primary key
    under (e.g. "event_id", "summary_id") — needed so a partition touched by
    more than one run can be merged/de-duped safely. Its VALUES are the same
    ids delete_by_ids() uses against Supabase; only the column name differs
    from the live table's "id".

    Returns True on success (including 'nothing to do'), False if ANY
    partition failed to archive (its rows stay live, safe, retried next run).
    """
    print(f"\n📦 [{label}] archiving rows where {filter_col} < {cutoff_value} ...")
    rows = fetch_all(table, columns, filter_col, cutoff_value)
    if not rows:
        print(f"  Nothing to archive — no rows older than the hot window.")
        return True
    print(f"  Found {len(rows)} rows eligible.")

    if flatten_fn:
        rows = flatten_fn(rows)

    for r in rows:
        r[id_field] = r.pop("id")

    by_partition = defaultdict(list)
    for r in rows:
        by_partition[str(r[date_field])[:10]].append(r)

    print(f"  Grouped into {len(by_partition)} partition(s): "
          f"{min(by_partition)} → {max(by_partition)}")

    prefix = f"_pilot_dry_run/{table}" if DRY_RUN else table
    verified_ids, failed_partitions = [], []

    for part in sorted(by_partition):
        part_rows = by_partition[part]
        object_key = f"{prefix}/{part}.parquet"

        rows_to_write = part_rows
        if r2_object_exists(object_key):
            try:
                existing = read_existing_rows(object_key)
                merged = {r[id_field]: r for r in existing}
                merged.update({r[id_field]: r for r in part_rows})
                rows_to_write = list(merged.values())
                print(f"  [{part}] file exists with {len(existing)} row(s) — "
                      f"merging to {len(rows_to_write)} total.")
            except Exception as e:
                print(f"  ❌ [{part}] could not read existing file to merge: {e}. "
                      f"Skipping this partition — its rows stay in Supabase.")
                failed_partitions.append(part)
                continue

        try:
            buf = write_parquet(rows_to_write)
            buf.seek(0)
            r2.upload_fileobj(buf, R2_BUCKET_NAME, object_key)
        except Exception as e:
            print(f"  ❌ [{part}] upload failed: {e}. Rows stay in Supabase.")
            failed_partitions.append(part)
            continue

        if not verify_upload(object_key, expected_row_count=len(rows_to_write)):
            print(f"  🛑 [{part}] verification failed. Rows stay in Supabase.")
            failed_partitions.append(part)
            continue

        print(f"  ✅ [{part}] {object_key} — {len(rows_to_write)} row(s).")
        verified_ids.extend(r[id_field] for r in part_rows)

    if DRY_RUN:
        print(f"  🧪 DRY RUN — would delete {len(verified_ids)} row(s) across "
              f"{len(by_partition) - len(failed_partitions)} verified partition(s). "
              f"Nothing touched.")
    elif verified_ids:
        deleted = delete_by_ids(table, verified_ids)
        print(f"  🗑️  Deleted {deleted} row(s) from {table} "
              f"(verified present in R2 first).")
    else:
        print("  🛑 No partition passed the verify gate. Nothing deleted.")

    if failed_partitions:
        print(f"  ⚠️  {len(failed_partitions)} partition(s) failed and were NOT "
              f"archived: {', '.join(failed_partitions)}. They remain intact in "
              f"Supabase and will be retried on the next run.")

    return not failed_partitions


# ─────────────────────────────────────────────
# Task 1 + 2 flattener — join product context in
# ─────────────────────────────────────────────
def flatten_with_product(rows):
    ctx = fetch_product_context([r.get("product_id") for r in rows])
    for r in rows:
        p = ctx.get(r.get("product_id"), {})
        r["product_name"]        = p.get("name")
        r["category_normalized"] = p.get("category_normalized")
        r["gender"]              = p.get("gender")
        # jsonb column can't ride into Parquet as a dict — stringify
        if isinstance(r.get("sizes_in_stock"), (dict, list)):
            r["sizes_in_stock"] = str(r["sizes_in_stock"])
    return rows


# ─────────────────────────────────────────────
# Task 4 — stale-product delisting (moved from
# scraper.py, no longer gated on the LCW run)
# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
# Brand-health guard for delisting
# ─────────────────────────────────────────────
# "Not seen for 14 days" means "gone from the catalogue" ONLY if the scraper
# was actually looking. If a brand's scrape has been dead (blocked, site on
# hold, engine broken — Mobaco sat frozen for weeks), every product it
# stopped reporting would be falsely delisted and a false "delisted" event
# written for each variant. Those events feed L1-13 (Product Delisted) and
# the lifecycle signals, so a false one quietly corrupts the data asset.
# Rule: only delist a brand that has written a price snapshot within the
# last BRAND_HEALTH_DAYS days. Skipped brands are logged, never touched.
BRAND_HEALTH_DAYS = 3


def healthy_brands():
    """Brands with a recent price snapshot. Returns (healthy, skipped)."""
    since = (date.today() - timedelta(days=BRAND_HEALTH_DAYS)).isoformat()
    recent, all_brands = set(), set()
    start = 0
    while True:  # page through products' distinct brands cheaply
        r = safe_db_execute(
            supabase.table("products").select("brand").eq("is_active", True)
            .range(start, start + 999)
        )
        rows = (r.data or []) if r else []
        all_brands.update(x["brand"] for x in rows if x.get("brand"))
        if len(rows) < 1000:
            break
        start += 1000
    for b in sorted(all_brands):
        r = safe_db_execute(
            supabase.table("price_snapshots").select("id")
            .eq("brand", b).gte("snapshot_date", since).limit(1)
        )
        if r and r.data:
            recent.add(b)
    return recent, sorted(all_brands - recent)



def delist_stale_products():
    """
    Drains the FULL backlog each run rather than a fixed 500/200-row slice.
    The old scraper version capped at 500 products / 200 variants per call
    — fine if it ran daily without fail, silently inadequate once it
    started skipping days (a 22,843-variant backlog was found sitting
    behind that cap in production). This version keeps re-fetching and
    updating in batches of 500 until nothing stale remains, however large
    the backlog is. Each production batch flips is_active/delisted_at
    before the next fetch, so the same rows are never re-selected — the
    loop provably terminates.

    DRY_RUN never mutates state, so a repeated fetch would return the same
    500 rows forever. Instead it asks Supabase directly for an exact count
    — giving an honest total rather than a batch-sized guess.
    """
    print(f"\n🏷️  [delisting] flagging products unseen for "
          f"{STALE_PRODUCT_DAYS}+ days ...")
    now_iso     = datetime.now(timezone.utc).isoformat()
    cutoff_seen = (datetime.now(timezone.utc)
                   - timedelta(days=STALE_PRODUCT_DAYS)).isoformat()

    healthy, skipped = healthy_brands()
    if skipped:
        print(f"  ⏸️  Brand-health guard: NOT delisting {', '.join(skipped)} "
              f"(no snapshot in {BRAND_HEALTH_DAYS} days — scrape not trustworthy).")
    if not healthy:
        print("  Nothing to do — no brand has a recent snapshot.")
        return True
    healthy_list = sorted(healthy)

    if DRY_RUN:
        p_count = safe_db_execute(
            supabase.table("products")
            .select("id", count="exact")
            .eq("is_active", True)
            .in_("brand", healthy_list)
            .lt("last_seen_at", cutoff_seen)
        )
        v_count = safe_db_execute(
            supabase.table("product_variants")
            .select("id, products!inner(last_seen_at)", count="exact")
            .is_("delisted_at", "null")
            .in_("products.brand", healthy_list)
            .lt("products.last_seen_at", cutoff_seen)
        )
        total_p = p_count.count if p_count and p_count.count is not None else 0
        total_v = v_count.count if v_count and v_count.count is not None else 0
        print(f"  🧪 DRY RUN — would delist {total_p} products and "
              f"{total_v} variants (full backlog, not a batch cap). "
              f"No flags changed.")
        return True

    # ---- Products: drain in batches of 500 until none remain ----
    total_products = 0
    while True:
        batch = safe_db_execute(
            supabase.table("products")
            .select("id, brand")
            .eq("is_active", True)
            .in_("brand", healthy_list)
            .lt("last_seen_at", cutoff_seen)
            .limit(500)
        )
        rows = (batch.data or []) if batch else []
        if not rows:
            break
        pids = [r["id"] for r in rows]
        safe_db_execute(
            supabase.table("products")
            .update({"is_active": False, "delisted_at": now_iso})
            .in_("id", pids)
        )
        total_products += len(pids)
    if total_products:
        print(f"  Marked {total_products} stale products as delisted.")

    # ---- Variants: drain in batches of 500 until none remain ----
    total_variants = 0
    while True:
        batch = safe_db_execute(
            supabase.table("product_variants")
            .select("id, product_id, size, color, products!inner(brand, last_seen_at)")
            .is_("delisted_at", "null")
            .in_("products.brand", healthy_list)
            .lt("products.last_seen_at", cutoff_seen)
            .limit(500)
        )
        vrows = (batch.data or []) if batch else []
        if not vrows:
            break

        event_rows = [{
            "variant_id":            v["id"],
            "product_id":            v.get("product_id"),
            "brand":                 (v.get("products") or {}).get("brand"),
            "size":                  v.get("size"),
            "color":                 v.get("color"),
            "event_type":            "delisted",
            "price_at_event":        None,
            "discount_pct_at_event": None,
            "was_on_discount":       False,
            "recorded_at":           now_iso,
            # v14.40 — delist is a lifecycle event, not a stock transition.
            # `witnessed` is deliberately left NULL: forcing these rows into
            # a witnessed/unwitnessed frame would overclaim. L1-13 (Product
            # Delisted) filters on event_type instead. seed_reason is stamped
            # so no row in this table is ever left unclassified.
            "seed_reason":           "not_a_stock_transition",
        } for v in vrows]
        for i in range(0, len(event_rows), 100):
            safe_db_execute(supabase.table("stockout_events").insert(event_rows[i:i + 100]))

        vids = [v["id"] for v in vrows]
        # v14.40 FIX — `is_in_stock: False` REMOVED from this payload.
        #
        # WHY THIS WAS WRONG: delisting means "we stopped seeing this variant
        # in the catalog", which is NOT an observation that it went out of
        # stock. Writing False here put an unobserved value into the exact
        # field that detect_and_write_stockout() reads as its `prev_stock`
        # baseline on the next run — WITHOUT writing a corresponding
        # stockout_event. When the variant later reappeared in the catalog,
        # the scraper compared real stock (True) against that fabricated
        # False and logged a "restock" for a sellout that never happened.
        #
        # Confirmed live: 100% of DeFacto's out-of-stock variants (1,100 of
        # 1,100) were delisted rows with zero fresh observations, and 100%
        # of DeFacto's 130 restock events were phantoms produced this way —
        # against 0 stockouts ever recorded. 1,405 events across all brands
        # were classified `delist_cycle` by the retroactive witnessed-flag
        # pass and are permanently excluded from inventory signals.
        #
        # SAFE TO REMOVE: nothing depends on this write. The canonical
        # active-variant filter is `p.is_active = true AND
        # pv.delisted_at IS NULL`, which already excludes these rows. The
        # is_in_stock value simply becomes what it should always have been:
        # the last genuinely observed state, frozen at delist time.
        safe_db_execute(
            supabase.table("product_variants")
            .update({"delisted_at": now_iso})
            .in_("id", vids)
        )
        total_variants += len(vids)
    if total_variants:
        print(f"  Recorded {total_variants} variant delisting events.")

    if not total_products and not total_variants:
        print("  Nothing stale — catalog is fully fresh.")
    return True


# ─────────────────────────────────────────────
# Main — each task isolated; one failure never
# blocks the rest, but any failure fails the job
# so it's visible in the Actions tab.
# ─────────────────────────────────────────────
def main():
    mode = "PILOT (dry run, no deletion)" if DRY_RUN else "PRODUCTION"
    print(f"🚀 Khabar housekeeping starting... mode={mode}")

    now = datetime.now(timezone.utc)

    # Task 1 — stockout_events (recorded_at, timestamptz)
    try:
        ok = archive_table(
            label="stockout_events",
            table="stockout_events",
            columns="id, variant_id, product_id, brand, size, color, "
                    "event_type, price_at_event, discount_pct_at_event, "
                    "was_on_discount, recorded_at, witnessed, seed_reason",  # witnessed/seed_reason preserved so aged-out stock events stay usable by the lake stitch
            filter_col="recorded_at",
            cutoff_value=(now - timedelta(days=STOCKOUT_DAYS)).isoformat(),
            date_field="recorded_at",
            id_field="event_id",
            flatten_fn=flatten_with_product,
        )
        if not ok:
            failures.append("stockout_events")
    except Exception as e:
        print(f"  ❌ stockout_events task crashed: {e}")
        failures.append("stockout_events")

    # Task 2 — price_events (recorded_at, timestamptz)
    try:
        ok = archive_table(
            label="price_events",
            table="price_events",
            columns="id, product_id, brand, price_before, price_after, "
                    "compare_at_price, discount_pct, direction, "
                    "sizes_in_stock, is_statistical_deal, is_flash_sale, "
                    "recorded_at",
            filter_col="recorded_at",
            cutoff_value=(now - timedelta(days=PRICE_EVENT_DAYS)).isoformat(),
            date_field="recorded_at",
            id_field="event_id",
            flatten_fn=flatten_with_product,
        )
        if not ok:
            failures.append("price_events")
    except Exception as e:
        print(f"  ❌ price_events task crashed: {e}")
        failures.append("price_events")

    # Task 3 — weekly_product_summary (week_start, date). Rows already
    # carry brand/category/gender — self-contained by design, so no join.
    try:
        cutoff_week = (date.today()
                       - timedelta(weeks=WEEKLY_SUMMARY_WEEKS)).isoformat()
        ok = archive_table(
            label="weekly_product_summary",
            table="weekly_product_summary",
            columns="id, product_id, brand, category_normalized, gender, "
                    "week_start, iso_week, iso_year, price_median, "
                    "price_min, price_max, price_open, price_close, "
                    "first_observed_price, discount_event_count, "
                    "max_discount_pct, avg_discount_depth_pct, "
                    "days_on_discount, sizes_total, sizes_in_stock_avg, "
                    "stockout_count, restock_count, is_active, delisted, "
                    "sample_days, recorded_at",
            filter_col="week_start",
            cutoff_value=cutoff_week,
            date_field="week_start",
            id_field="summary_id",
        )
        if not ok:
            failures.append("weekly_product_summary")
    except Exception as e:
        print(f"  ❌ weekly_product_summary task crashed: {e}")
        failures.append("weekly_product_summary")

    # Task 4 — stale-product delisting (state flags, no deletion)
    try:
        if not delist_stale_products():
            failures.append("delisting")
    except Exception as e:
        print(f"  ❌ delisting task crashed: {e}")
        failures.append("delisting")

    # Task 5 — weekly_variant_exception (week_start, date). Rows already
    # carry variant_id/product_id/size/color/price — self-contained by
    # design, same as Task 3, so no join needed.
    try:
        cutoff_week = (date.today()
                       - timedelta(weeks=WEEKLY_VARIANT_EXCEPTION_WEEKS)).isoformat()
        ok = archive_table(
            label="weekly_variant_exception",
            table="weekly_variant_exception",
            columns="id, variant_id, product_id, week_start, iso_week, "
                    "iso_year, size, color, price, is_in_stock, "
                    "days_in_stock, stockout_count, restock_count, "
                    "price_median, price_min, price_max, "
                    "discount_depth_pct, price_diverged, recorded_at",
            filter_col="week_start",
            cutoff_value=cutoff_week,
            date_field="week_start",
            id_field="exception_id",
        )
        if not ok:
            failures.append("weekly_variant_exception")
    except Exception as e:
        print(f"  ❌ weekly_variant_exception task crashed: {e}")
        failures.append("weekly_variant_exception")

# Task 6 — weekly_bestseller_summary, same pattern as Task 5.
    try:
        cutoff_bs_week = (date.today()
                          - timedelta(weeks=WEEKLY_BESTSELLER_WEEKS)).isoformat()
        ok = archive_table(
            label="weekly_bestseller_summary",
            table="weekly_bestseller_summary",
            columns="id, product_id, brand, week_start, iso_week, iso_year, "
                    "rank_best, rank_worst, rank_avg, rank_close, "
                    "rank_change_vs_prev_week, sample_days, recorded_at",
            filter_col="week_start",
            cutoff_value=cutoff_bs_week,
            date_field="week_start",
            id_field="summary_id",
        )
        if not ok:
            failures.append("weekly_bestseller_summary")
    except Exception as e:
        print(f"  ❌ weekly_bestseller_summary task crashed: {e}")
        failures.append("weekly_bestseller_summary")

# Task 7 — stockout_events witnessed reclassification.
#
# The scraper writes `witnessed = true` provisionally on every new event: at
# insert time it can prove both endpoints of the transition were directly
# observed booleans for that variant, but it holds no event HISTORY, so it
# cannot see the two failure modes that only appear in sequence:
#
#   orphan_restock       — a restock with no stockout ever recorded before it.
#                          The interval it implies is meaningless because we
#                          never witnessed the sellout it supposedly ends.
#                          Historically 69% of all restock volume.
#   duplicate_transition — the same event type twice in a row for one variant.
#
# This task re-judges every event in the recent window against that variant's
# FULL history and demotes the ones that don't hold up. It runs AFTER Task 4
# so it sees the delist events written this run.
#
# Idempotent: re-running over the same window produces identical results, so a
# missed week is harmless as long as lookback_days covers the gap. Set to 9,
# not 3: housekeeping runs WEEKLY (Mon 03:40), so a 3-day window would leave
# four days of every week unclassified. 9 covers the full week plus two days
# of slack for a skipped run.
    try:
        res = safe_db_execute(
            supabase.rpc("reclassify_stockout_events", {"lookback_days": 9})
        )
        rows = (res.data or []) if res else []
        if rows:
            summary = ", ".join(f"{r['reason']}={r['rows_changed']}" for r in rows)
            print(f"  Reclassified stockout_events — {summary}")
        else:
            print("  Reclassifier ran — no events in window.")
    except Exception as e:
        print(f"  ❌ witnessed reclassification crashed: {e}")
        failures.append("reclassify_stockout_events")

# Task 8 — department fallback fill.
#
# `department` is stamped by the separate taxonomy job, which pattern-matches
# the product TITLE against category_map. That matcher is authoritative and is
# NOT touched here — it reads the full title and can make calls this fallback
# cannot (sleepwear shorts belong in sleepwear_homewear, not bottoms).
#
# But when no pattern matches the title, it leaves department NULL — even when
# category_normalized is already a perfectly good answer. That gap was 21,162
# products (30.6% of catalog) as of July 2026, and it silently dropped a third
# of every cross-brand category comparison, which is the core sellable claim.
#
# This fills ONLY those NULLs, from category_normalized, and never overwrites a
# value the matcher set. 'uncategorized' and 'other' are deliberately absent
# from category_department_map so they stay NULL — a named gap, not a guess.
    try:
        res = safe_db_execute(supabase.rpc("backfill_departments", {}))
        rows = (res.data or []) if res else []
        if rows:
            r = rows[0]
            print(f"  Departments filled: {r['filled']} "
                  f"(still NULL: {r['still_null']} — genuinely uncategorized)")
    except Exception as e:
        print(f"  ❌ department backfill crashed: {e}")
        failures.append("backfill_departments")
    
    
    if failures:
        print(f"\n🏁 Housekeeping finished WITH FAILURES: {', '.join(failures)}. "
              f"Failed tables remain fully intact in Supabase and will be "
              f"retried next run.")
        sys.exit(1)
    print("\n🏁 Housekeeping complete. All tasks succeeded.")


if __name__ == "__main__":
    main()
