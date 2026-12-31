# History inventory

In Advanced mode open Data → Observability → History inventory. Select Refresh inventory to begin. The scan uses the selected period, defaulting to 180 days. Refresh manually to repeat. There is one asynchronous scan per operator profile. A scan reads the local service and current profile. It does not import history or use Data exclusions. The last result stays in memory until restart. A period change during another scan may require another refresh.

The requested window ends at a fixed UTC second. Dates in the interface are displayed to whole seconds. Native rows may be more precise. Day buckets include the two boundary days. Current and undated sources cannot be assigned to that window. Reads are sequential, so an in-flight transition may be visible on one side only. A gap between observations can represent inactivity, cleanup or collection downtime. Empty means the query found no qualifying rows. Unsupported includes absent legacy tables. Denied indicates a permission failure. Unavailable indicates no usable reply. Incomplete means truncation, invalid fields or a timeout. No coverage percentage is implied.

## Read sources

| Evidence | Core Lightning | Lightning Fork |
| --- | --- | --- |
| Forwarding | listforwards by created index. received_time, falling back to resolved_time in fractional Unix seconds. in_channel and out_channel are SCIDs. in_msat, out_msat, fee_msat are integer msat. HTLC identifiers, resolution, failure code and indexes may be absent. | ForwardingHistory through /v1/switch. Numeric channel IDs converted to SCIDs, timestamp_ns or whole seconds, amt_in_msat, amt_out_msat and fee_msat. The single reported time cannot separate receipt and resolution. Page offsets are not durable identities. |
| Failures | failed, local_failed and offered represent downstream failure, local failure and pending parts. Other statuses stay unknown. | Only observed failures in forward-failures.sqlite by stamp in ns. No inference of type, amount or stream coverage from settlements. |
| Channels | listpeerchannels, listclosedchannels, listhtlcs. Current state, funding and alias presence, pending HTLCs, available balance fields and retained state changes. | Open, pending and closed channel REST lists. Balance presence is distinct from exact spendable and receivable liquidity. Pending groups may overlap. |
| Own activity | listsendpays parts by created_at, paid invoices by paid_at, listchainmoves and listchannelmoves by timestamp. | ListPayments by creation_date including incomplete payments, nested HTLC parts, settled invoices by settle_date, wallet transactions by time_stamp. Times in seconds. No CLN movement ledger. |
| Network | listnetworkevents timestamps in seconds, connection transitions and hourly ping aggregates in ns. Read autoclean ages when available. askrene-listlayers counts layers and constraints. | Mission Control pairs are learned estimates. No retrospective connectivity or ping stream is assumed. |

The journal index uses receipt time in whole seconds. Stable settlement references include the incoming HTLC ID when available. Remaining matches use equal incoming and outgoing SCIDs, second, outgoing msat and fee msat, preserving multiplicity. A duplicate key or conflicting amounts can be ambiguous. A surplus is a candidate for investigation only. Richer evidence overlaps matches. Incomplete inputs cannot establish missing counts. Missing match fields are excluded from comparable totals. Fees are actual forwarding fees. A failed part says nothing about lost revenue.

Job receipts use creation time, attempt rows use their own times. Undated attempts within selected runs remain flagged. Match the Simple log to job attempts by run, label and amount even if clocks differ. Prepared and conflicting receipts remain unresolved. The seven-day log may lose resolved detail. Current settings cannot recover past policy choices. Hourly channel samples, aggregate rows and distinct hours measure different quantities. Retained topology maps have capacities and node summaries, without a complete per-direction policy history.

Native indexed reads have 500-row pages and at most 160 pages per source, 300 for network events, with no automatic retries. Local reads use short read-only connections, a 5,000-job and 40 MB job budget, 50,000 log rows and 80,000 indexed settlements for comparison. The scan stops starting reads after 65 seconds. Individual requests have separate timeouts. Results describe observed data only. No raw RPC replies or identifiers are returned to the browser.

If a private preservation snapshot exists, the scan checks its local digest. This detects accidental damage. It does not authenticate against hostile local edits. Refresh never creates a snapshot.

## Interpreting evidence

CLN reports local ownership in msat. Remote ownership can be derived only when total and local values are valid. LND reports balances in sat. Counts include explicit zeros. Spendable and receivable amounts are separate. A local policy requires both base and proportional terms on the same record. LND graph direction must match the pinned node. A missing graph policy may reflect permissions or a private channel.

Attempt groups use run and label. Amounts must agree for a match. Multiple observations from one source are ambiguous. Failed and prepared records may contain quotes. Settled fees are counted once when known and undisputed. A missing fee stays unknown without another settled observation. Undated attempts belong only to runs in the window. Their uncertainty also affects overlap. Earlier jobs can still have dated attempts in the period.

A snapshot digest verifies bytes only. Keys for peer and attempt references are local to the original snapshot. They cannot establish equality with another scan. Read its own cutoff and limitations separately. Network event counts include individual pings. Snapshot transitions exclude pings and each ping summary represents a peer-hour. Native caps can omit the newest rows. Time before sampling began is distinct from gaps within the sampled span or time since the last observation.

## Collection health

Advanced → Data → Observability → Collection health. Start monitoring opts this profile in. Pause stops only health checks. Resume begins a new session. The dashboard service runs the worker while browsers are closed. Refresh health reads local metadata. Refresh inventory is separate. Integration clients cannot change this preference.

One local check runs promptly and then every 60 seconds. CLN checks its pinned build, fork checkpoint at connection, header and block counts, IBD and daemon warnings. Lightning Fork checks certificate, pinned identity, version, chain checkpoint, graph and chain sync and recent header time. A successful response may still report degraded synchronization. A missed contact beyond 90 seconds is stale. Review the selected node before pausing and resuming a mismatch. Do not broaden daemon permissions.

The separate observations.sqlite ledger retains health metadata on a rolling 180-day target. The latest status, first check, session and open interval markers can outlive individual samples. Expiry runs in bounded batches on checks. Pauses and downtime delay pruning. Stop times for unclean exits remain unknown. A backwards clock change can reverse UTC endpoints. Counts describe retained checks only. Collection provides no evidence of route availability, forwarding or liquidity coverage.

Keep the profile directory private (0700) and database and sidecars owner-only (0600). Below 64 MiB free, writes stop. Restore space and check status. Retry a busy database. For integrity or schema errors retain all files together, check the installed version and use a compatible dashboard. Never replace the financial journal to repair monitoring. After correcting a startup fault, restart the dashboard during a safe window and verify status.

## Live observations

Advanced → Data → Observability → Live observations. Recording starts only after an operator selects **Start live observations**. Leave the dashboard service running. The browser may close. Refresh observations shows the latest recorded data. Pause affects these feeds together. Health, the older LND failure watcher, jobs and automation keep their own settings. The dashboard never sends a payment or changes fees to exercise a feed.

The rolling target is 180 days from activation. This local database contains sensitive channel, peer, liquidity, policy and routing metadata. Its budget defaults to 1,024 MiB including the shared health database and WAL. Change it in MiB and select Save budget. The warning starts at 80% of budget or below 768 MiB free. Recording stops accepting new economic evidence within 4 MiB of budget or below 512 MiB free. Restore disk space or raise an appropriate budget. Allow time for retry and check for gaps. Keep the financial journal separate. Never delete or replace it for an observation fault.

- CLN polls independent creation and update indexes every five seconds, with overlapping reads and periodic checks of unresolved rows. Missing rows, a reset or downtime limit coverage. A jump does not quantify losses. An unexpected reset stops forward acceptance. Preserve the store and investigate the source before continuing. Binding failures stop live collection.
- Lightning Fork keeps the existing HTLC stream and separate paged settlement history. Matching channel and HTLC IDs can link stream changes within a session. Repeated settlement parts retain multiplicity. There is no general one-to-one history to stream mapping. Do not sum the two. A stream interruption cannot be repaired by a settlement query. Some incoming locks lack enough detail to classify.
- Inspect a recent part to compare receipt, resolution and the time Zeus first recorded the outcome. A history query can show a later resolution even when receipt preceded the cutoff. The local timeline records only what was observed, beginning at activation. Parts are not a unique payment count. Only a settled part with a known fee has confirmed revenue. Owner traffic may appear.
- Channel samples run every minute, with coalesced post-event refreshes. The one-second trigger target starts at detection. External changes may first appear at a scheduled sample. Gaps, missing generation evidence, overlapping reads or age beyond 90 seconds prevent a prior-state join. A channel that disappears may have closed, spliced or become unavailable. Peer equality alone cannot resolve it. Local terms and gossip cannot establish what a payer knew.
- The review window shows up to 30 recent parts, 32 lifecycle observations per selected part, 250 current channels and 20 recently absent generations. Samples that have identical fields still record the observation time. First and last observed policy boundaries are not guaranteed effective times.

The additive live schema is independently versioned. Older health-only dashboards can continue to use their unchanged tables. During a downgrade live observations are unavailable. On re-upgrade check the saved preference and interruption interval. Preserve the database and sidecars together. Use a consistent SQLite backup before switching dashboard code.

### Live observation integrity

Enabled intervals include activation or resume and exclude the pause instant. The original activation and current interval appear separately. A dashboard restart leaves the interval open and records an interruption. Only confirmed offers count as pending. An interrupted offer retains its previous evidence and no paused outcome. Reconfirmation or a valid later resolution can update it. An outcome from a prior interval first discovered after a pause remains uncertain.

CLN listforwards reads increasing native indexes from 1 or the next durable cursor, independently for creations and updates. No time ordering is assumed. The observed highs are upper bounds. Each transaction commits both page positions and part changes. Scanned positions may include holes, which remain explicitly unresolved. Tail checks run during catch-up. Existing installations rescan retained indexes, restrict additions to the current interval and label late discovery. Older coverage remains unverified. Sparse keys, pruning and clock changes can limit attribution. A successful current check cannot establish past completeness.

Part details compare samples bracketing receipt within 90 seconds. They distinguish local enforcement, local policy, outgoing gossip and the last eligible Zeus verification. Recorded time refers to the writer processing the callback, separate from callback time. Historical verification rows without that timing are ineligible. A missing input prevents a quote. A zero base is valid. These observations cannot establish the exact policy transition, what a payer saw or revenue. LND failure codes and details use known enum names. Unknown values stay unknown. Temporary failure alone does not establish liquidity depletion.

## History recovery

Open Advanced → Data → Observability → History recovery. Choose the sources and a UTC interval of at most 180 days. The start is included and the end excluded. Select **Preview recovery**. Preview uses disposable bounded memory. Version 1.4.1 compresses large supporting records in memory and stops the scan if the temporary database fills. On a limit warning, select fewer sources or a shorter interval.

If a large combined import in 1.4.0 reported completion with missing sources, preview the same interval and sources again. Check the source counts and new links before confirming. Repeated imports skip identical evidence. Changed source data can add new observations. It does not activate either monitor or create an import checkpoint. The latest preview is shared by authenticated operators on this dashboard and is lost on dashboard restart.

Expand a source and select **Inspect groups**. The first table shows mutually exclusive dispositions. States and missing fields are separate dimensions. Group rows use UTC event days and a separate resolution basis where available. Pairs are directional short channel IDs. A question mark means no proven mapping. A source may have no eligible rows. Pruning, missing timestamps, unavailable methods or a partial read prevent claims of absence. The snapshot digest and cutoff are comparison metadata only.

- Forward parts use independent CLN creation and update scans, with a final update sweep. Indexed holes lower confidence. CLN creation IDs share the live identity within the profile epoch. The installation, chain pin, node and backend are bound before reading. A decreasing watermark blocks the plan. A reset followed by reuse beyond the old watermark cannot always be detected. Investigate resets before continuing.
- LND reads overlapping seven-day settlement windows, assigning each timestamp to one interval. Repeated identical records retain their multiplicity. There is no inferred failure timeline. Stream and legacy failure evidence remain separate. Legacy settlement references use the historical timestamp conversion. A unique compatible match requires exact direction, whole second, outgoing msat and fee. Ambiguous multisets preserve occurrences without assigning individual links. Index-only records remain unconfirmed. Compare native and index columns separately. An apparent disagreement can reflect different observation or cleanup times.
- Simple and job receipts use opaque run and attempt references with compatible amount and outcome. Costs use settled evidence in msat. Prepared or undated results do not prove expenditure. A group can contain retries. Payment and invoice rows remain separate, without payment secrets or speculative links. Manual and operator-test activity can be present. No strategy profit is calculated.
- Supporting rows include dated lifecycle transitions where available, separate movements, connection buckets, peer-hour ping counts, hourly samples, last-seen identifiers and compact map and run summaries. Short channel IDs alone cannot prove funding generations. Fee samples use msat base and ppm, strategy liquidity inputs use sat, and balance sample arrays retain owned, capacity, spend, demand and rate in source order. No full graph payloads, current-policy backfill or undated HTLC reconstruction. No wallet database or external backup reads.

**Import reviewed history** requires confirmation. The service reprojects the selected window, validates the reviewed digest and writes evidence in batches of 96 through the observation writer. Only matching projected inputs can resume. New activity outside the interval is separate. A changed source, monitor settings, uncertain identity, insufficient space or expired data can require a new preview. Stop after batch preserves committed work. Reopen this section after interruption to resume. A fresh approved plan supersedes the last checkpoint once its first batch commits. Already linked evidence remains intact. A repeat preview of unchanged inputs shows no new links. Source subtotals are repeated for comparison and never posted to accounting.

The storage estimate uses projected row sizes plus an allowance for indexes. Disk pages, WAL and subsequent updates vary. The shared budget includes both monitors. The free-space reserve is 512 MiB. Evidence expires by event time or run anchor in bounded batches during imports and live maintenance. Pauses can delay cleanup. Reads are limited to five minutes, 128 MiB of scratch database, 60,000 native parts and 60,000 index rows, 160,000 projected rows and 120,000 group keys. Narrow the window or select fewer sources when limited. Native cleanup may already have removed evidence. Imports cannot establish earlier local knowledge. During rollback retain the observation file and sidecars. Older versions ignore the additive recovery tables.

## Recovery projection and older checkpoints

Expand a recovery source to inspect field counts. Available counts non-null inputs. Preserved counts accepted numeric values, including zero. Excluded counts rejected inputs. Missing counts absent or null expected values for detected sizes. Unknown names are aggregated under other. Only selected, readable observations contribute to these field counts. A historical size is taken from its original satoshi suffix or benchmark object. A size absent from all fields cannot be inferred. No current settings fill gaps.

- Fee samples retain fixed charges in msat, proportional and effective rates in ppm, percentile ranks in percent, capital and liquidity in sat, and counts in producer units. Network effective is the effective node count. Network fields are prefixed in the summary to distinguish them from peer prices.
- Strategy samples preserve the producer's original units, including sat balances, fractional ratios and percent uptime. Economic samples retain the original arrays. Remote balance in the additional msat projection is capacity less owned when both are valid. This calculation does not establish spendability.
- A receipt before the cutoff can have unknown outcome. A later window can supply the settlement under the same forwarding identity. Never sum receipt and resolution dimensions. Ambiguous settlements keep separate native identities without credit as newly discovered transactions.
- Daily availability and connection counters can grow throughout the UTC day. Repeating a partial day keeps the first imported snapshot for each peer and source. Include the whole day after midnight UTC to link an updated total to the same observation. Use the latest total and never add snapshots together.
- Peer-hour ping contributions use retained creation indexes. Overlapping scans contribute only unseen members. Historical aggregates without indexes remain separate with uncertain overlap. Do not sum those counts with indexed contributions.
- An interrupted OBS-04 plan needs a fresh preview for its original dates and groups. No import starts automatically. Its previously committed evidence remains readable. After review, a newly approved plan replaces the former checkpoint on the first successful batch. A matching interrupted OBS-04.1 plan supports ordinary resume. If nothing is new, leave the original checkpoint in place.

## OBS-05 private candidate

In Advanced mode open Data → Observability → Decisions & own activity.
Review collection requires a running live observation monitor and separate
consent for this profile. It can record payment and invoice metadata, routes,
settings, decisions and job outcomes while the browser is closed. No schedule
is required. Stop collection leaves retained observations subject to the
shared storage budget and 180-day target. Pauses and outages can leave gaps.

Select a filter and a whole-sat size, refresh and expand a decision. Compare
run, revision, policy, source times, constraints and replay. Later observations
are separate evidence. A matching replay verifies arithmetic only. Review feed
cadence, backlog and missing inputs before interpreting costs. Gross uses
settled identifiable sends and journal evidence, excludes transfer principal
and does not include unattributed chain fees. Unknown test status stays unknown.
Old recovery facts cannot establish earlier decisions. No import is needed.

Expand the journal feed here to inspect a scan. A backlog with no issue
means another page is due. The cursor and attempt offset show progress.
An issue marks a failure or interruption. A clean final page clears the
backlog. The first fresh scan sets a baseline. The next timely scan can
credit the interval from `coveredFrom` to `checkedThrough` (first page).
`completedAt` shows when that evidence became available (final page).
These times are Unix nanoseconds. An earlier historical cutoff cannot use
the result. Old point checks remain points. A restart, consent change or
failed scan requires fresh coverage. A current journal can still have
unknown historical time.

Decision capture wakes a single writer as soon as evidence arrives. Its
FIFO holds up to 4,096 records and 16 MiB of serialized data including
the batch being committed. Refresh Decisions & own activity to see the
pending count. A queue overflow or failed write adds to the lifetime
loss counter. A restart warning means in-flight evidence is uncertain.
These counts do not measure failed payments.

## Market and reliability · private review

Open Advanced → Data → Observability on the intended profile. Review collection covers decisions. Review market collection separately covers sensitive topology, peer history, routing estimates and transaction links. Both start off on new profiles. Cancel either prompt to leave that choice unchanged. If a prompt fails to appear, refresh and check the recorded state. Do not retry by sending a manual request. Pausing live observations suspends capture. Stopping market collection leaves retained history private on disk.

Use Inspect with a UTC cutoff to page through advertised directions as observed locally. Latest returns to current evidence. Feed counters show current collector health even for a historical selection. Check gaps, age and permissions before interpreting an empty view. A disconnected peer requires peer evidence. Missing daemon visibility is unknown. A route failure alone cannot establish depleted liquidity.

Open **Data → Observability → Market & reliability → Refill replay**. Market records and replay share one cutoff selection. Check the effective replay cutoff before comparing results. Expand recorded refill and replay separately. The comparison follows the same observed forward parts in both cases until the first conflict or evidence limit. Check the donor, return, time, fee and native rooms. A dependent fee is exposure under fixed traffic. Never add overlapping exposures or infer realized profit. A missing decision, unresolved settlement or changed state can prevent comparison.

Review current costs under Decisions. Match chain coverage, corrections and ownership before using daily totals. Unknown fees, shared costs and partial reports require review. The 180-day projection measures compressed writes and excludes SQLite overhead. Check actual disk use too. Back up the entire private profile consistently before an upgrade. Never share the store, route details or screenshots from a real profile.

### Checking replay coverage

Continuity shows lifetime losses. Expand Decision gaps & fresh sample times for affected sessions and the first subsequent sample. A new sample must also pass freshness, generation and cost checks. During catch-up the comparison can stay at the last fully reconciled UTC cutoff. An unknown result or an older cutoff cannot establish what happened on unread pages. LND settlement history lacks the required receipt order.

After a gap in peer visibility, measure only from the first reliable sample. Inspect ambiguous transaction reasons before using daily totals. Conflicting inputs are excluded from known gross until evidence supports a charge. Keep the original observations and consent choices.

## Liquidity history

Open **Data → Observability → Liquidity history**. Choose a period and filter, set the channel and amount, then choose **Inspect interval**. Expand Directional flow for all sizes. Waiting comparison uses the selected outgoing channel. Evidence & reconciliation contains the amount evidence pager. The flow ledger has a separate pager.

## Availability by amount

For edits, use **Annotations** in Evidence & reconciliation to open **Data → Observability → Other nodes I own & annotations**. Check the displayed generation, interval, page and revision. Choose the node, channel or job and review the effective dates. If the selection changed, load the new context before saving. Use **Liquidity** to return. Expanding or collapsing a row never changes collection or recovery.

In Data → Observability → Liquidity history choose a funding generation, its role, the opposite generation or all counterparts, and an outgoing size in whole msat. Use the amount suggestions for capacity fractions (0.1%, 1%, 10% rounded down to whole sat) and recorded sizes. Choose 1, 7, 30, 90 or 180 days or enter UTC dates. Inspect interval includes the start and excludes the end. Use the resulting timestamp and revision when comparing views. Auto Fees, Auto Rebalance and Statistics link here. No collector is started.

Read the first supported block, its observed duration and the next feasible sample. A gap bounds the sequence. Reverse settlements and linked paid jobs can precede recovery without explaining it. Waiting uses the latest eligible recorded comparison through its own safe cutoff. Exposure describes a dependent part and contributes nothing to earnings. Neither a failed part nor silence measures unmet demand.

- Local availability combines simultaneous incoming room for the amount plus fees and outgoing room for the amount. An unchanged successful observation refreshes the 90-second limit. The union counts each instant once. Missing constraints can prevent a positive result even on a channel that actually forwarded. CLN lacks a reported outgoing slot limit. Fork balances are estimates. No remote path is inferred.
- Open Source continuity for checked time, cadence and lag. Open Settlement reconciliation for the independent retained count and sums. Review Part evidence for the initial and corrected outcomes, pre-state, measured amounts and timing. The first missing reason counts a part once. Independent reasons can overlap. Old snapshots and backfill cannot supply missing minutes.
- The hourly rate counts aligned settlements only during the intersection of selected feasible time and verified forward coverage. A measured zero requires a positive denominator and supported receipt ordering. Realized ppm uses actual earnings and outgoing volume. Net uses gross earnings less supported operating costs over all elapsed days. Missing feeds, uncertain costs, mixed-size attribution and unresolved forwarding outcomes can withhold it. Monetary values in details are msat. Times are UTC ns unless labeled otherwise. Ratios retain their integer numerator and denominator.
- Other nodes I own starts empty. Enter only a public node ID and its effective UTC interval. A local digest represents the declaration. Adjacency and a visit on a recorded own route say nothing about third-party origin. Select a channel or a recorded job to annotate origin, purpose, confidence and exclusion independently. Save a replacement with the same scope and dates or choose Remove. Refresh after a revision conflict. Compare gross and filtered results. No annotation changes the journal, policies, schedules, existing exclusions or liquidity history.
- Aggregate report exports counts, amounts and ratios only. Keep the detailed view private. Pages show up to 25 entries per list and retain the evidence cutoff. Current disk use includes indexes and sidecars. Encoded writes include initial checkpoints and cannot predict settled growth. If a read is limited, narrow the interval. Do not treat a limited report as an empty result.

### Distinguish room recovery from full feasibility

Open Room shortages to inspect each episode. Sending uses the outgoing amount. Receiving uses the outgoing amount plus the applicable fee and requires a common known threshold across the selected counterparts. Choose one opposite channel if prices differ. Missing CLN outgoing slots leave full feasibility unproven even after spendable room returns. The last short sample and first sufficient sample bound the change. A gap, ambiguous generation, changed receiving threshold or end of range can leave restoration unknown. A pause before the selected start still invalidates earlier evidence until a fresh check.

Compare reverse settlements and paid refills for this channel with those matching the selected direction. Reverse activity must begin and resolve inside the episode. Missing amounts and unresolved timing remain separate. A paid return through another channel may restore room without becoming a cost of the selected pair. Ownership and manual labels can overlap. No sequence proves an organic cause.

Rate evidence shows eligible seconds and counted parts before and after filtering. Channel tests, exclusions and dated ownership remove matching counterpart time and parts together. Another eligible counterpart keeps that instant available once. Job labels alone remove no time. Gross room, elapsed time, settlements and observed net stay unchanged. Pending or interrupted parts leave known earnings visible and withhold net until the evaluation includes a terminal outcome. Later knowledge is flagged in Part evidence. Aggregate downloads omit event details and dates.

### Waiting for outgoing room

In Data → Observability → Liquidity history → Availability by amount, select Outgoing, a generation, interval and threshold. Under Waiting comparison select exact size or enter both inclusive attempt limits, then inspect the interval. The band changes the receipts considered, never the room threshold. Compare the full population with any selection. Return to exact size to remove the band.

A start needs a fresh sufficient observation before a short one. Follow it for up to one hour from first short. Compare receipt time with the last short and first restored samples. Resolution time places a settlement. An attempt inside that bracket leaves the order uncertain. A manual preparation can interrupt observation even without proof of payment. Missing receipt history, price coverage or continuity limits the comparison. LND outcomes cannot supply missing receipts.

Room fraction excludes unknown time. Native sending room already accounts for reserves and locks. Sufficient room does not establish pair feasibility. A smaller lock total does not identify a release. Count a linked refill fee once and keep any forwarding fee exposed in fixed replay separate. Never add results across thresholds or overlapping windows. No control decision uses these observations.

#### Reading historical waiting results

If a compressed poll run extends beyond the knowledge cutoff, Zeus credits only the prefix guaranteed by the largest permitted gap between checks. Exact intermediate check times were not stored. A page revisited after compression can lose precision near the cutoff.

A native payment fee belongs to the interval containing its resolution. Job confirmation may be later. Journal observations alone cannot locate settlement precisely. Check Charges and attribution for unassigned fees and withheld net. A preparation tied with a room sample leaves order unresolved. Selecting an excluded pair removes its starts from the filtered denominator. Simultaneous parts retain individual sizes and can leave the first outcome unresolved even when physical room returned.

#### Incomplete refill records

Use the waiting comparison and Charges and attribution together. A missing completion time leaves a possible interval. Its lower bound can come from payment creation or a recorded preparation. A settlement observation supplies an upper bound. An unknown start means the retained data cannot establish when payment began. A scheduled confirmation alone cannot establish dispatch during the shortage.

An undated charge appears once in the known subtotal at observation. Its possible interval can prevent a conclusion about an earlier shortage without assigning the charge to that earlier period. When a native payment lacks a join key, a journal or decision amount that could describe it is shown separately. Do not add that amount to gross. Two distinct native payments can have identical amounts and fees. Incomplete evidence can leave net unavailable even when room recovery is clear.

### Directional flow

Open Data → Observability → Liquidity history. Choose the period and analysis filter, then Inspect interval and open Directional flow. The table covers all sizes on this node. Sort by a column or use the mobile sort control. Select a funding generation for its amount inspector. Expand Timeline for the selected generation or Node part ledger for both legs, the local receipt used in transaction lookup, the forwarded amount and settlement time. The tables share an exclusive UTC end and an evidence cutoff. The Routed transactions display filter is independent.

Amounts use integer msat internally. The table displays sat with three decimal places. A settlement can have an earlier receipt. Unknown settlement times, conflicting identities and unavailable legs cannot complete the reconciliation. Partial rows show retained subtotals. Parts do not count independent payments. Fees are counted once at node level before leg filters. Balance change, transfer principal, paid fees and unallocated costs have different meanings.

Eligible outflow starts at zero in each covered segment. Later incoming settlements consume earlier outflow once, oldest first, across counterparties. No surplus is carried forward. The denominator includes unmatched eligible outflow even after a break. Gaps, unordered ties, uncertain evidence and interventions interrupt matching. A dash means no estimate. Operator origin remains unknown.

Compare adjacent samples for changes in owned funds, spendable room, outgoing locks and constraints. A lock decrease with flat ownership supports temporary release. Amount and time alone cannot identify an HTLC. Crossing the amount threshold does not prove strict feasibility, settle the historical waiting order, forecast a refill or establish profit. Collection and annotations remain in Data.
