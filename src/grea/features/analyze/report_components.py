"""Building blocks of the analysis report: style sheet, script, icons, page head, metric cards, cards, tables, charts,
picture grid and side-by-side comparison.

The report is a folder: ``index.html`` and ``assets/`` (``report.css``, ``report.js`` and pictures). Every block here
returns an HTML string that relies only on those two files, so a later analysis phase (for example the screenshot
comparison) builds its section from the same blocks and looks like the rest of the report.

- The overview, the metric figures and the main tables are written into the HTML; with scripts off they are all
  there. The script adds behaviour: theme switch, number roll, chart entrance, linked highlighting, treemap
  drill-down, section highlight, reading progress, table sort, search and folding, view switches, picture zoom and
  the comparison slider.
- Nothing comes from the network: the script is our own, charts and icons are SVG, fonts are the system's.
- Colours: one accent and neutral greys carry the page. Charts that must tell parts apart use the categorical slots
  in their fixed order (validated light and dark steps); "other" is neutral grey; each such chart has a legend.
  Colours are CSS variables, so the dark theme swaps them in one place.
"""

import html
import math
import zlib

FONT = '-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC",sans-serif'
MONO = 'ui-monospace,"SF Mono",Menlo,Consolas,monospace'
SLOTS = 6  # categorical slots a chart may use; past that, parts fold into "other"
CSS, JS = "assets/report.css", "assets/report.js"
PRINTED_ROWS, LONG_TABLE = 100, 300  # a table with more than LONG_TABLE rows prints its first PRINTED_ROWS

_DARK = """color-scheme:dark;--bg:#0e1014;--surface:#161920;--raised:#1c2029;--ink:#e7e9ee;--muted:#a3a9b4;--faint:#7c838f;
--line:#2a2f39;--grid:#262b35;--accent:#4b97ee;--accent-ink:#86b9f4;--accent-soft:#18263b;--other:#4a505b;
--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#d28e05;--s5:#e24d8b;--s6:#0aac23;--hero-a:#08101f;--hero-b:#112443;
--shadow:0 1px 2px rgba(0,0,0,.45)"""

STYLE = """
:root{color-scheme:light;--bg:#f3f4f7;--surface:#fff;--raised:#f8f9fb;--ink:#151922;--muted:#5d6470;--faint:#8c929d;
--line:#e3e6eb;--grid:#ebedf0;--accent:#2370cd;--accent-ink:#1b5fb3;--accent-soft:#e9f1fb;--other:#c6cbd2;
--s1:#257de0;--s2:#f47230;--s3:#00b894;--s4:#f2a600;--s5:#ee7fac;--s6:#008a17;--hero-a:#0d1a33;--hero-b:#16335f;
--hero-ink:#f2f5fa;--hero-muted:#a9b6cc;--shadow:0 1px 2px rgba(16,24,40,.05),0 1px 3px rgba(16,24,40,.06);--radius:12px}
:root[data-theme=dark]{DARK}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){DARK}}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.65 FONT;-webkit-font-smoothing:antialiased;overflow-x:hidden}
.num,.kpi .value,td.num,svg.viz text{font-variant-numeric:tabular-nums}
.progress{position:fixed;top:0;left:0;height:3px;width:0;background:var(--accent);z-index:20}
.layout{display:grid;grid-template-columns:212px minmax(0,1fr);max-width:1400px;margin:0 auto}
.nav{position:sticky;top:0;align-self:start;height:100vh;overflow:auto;padding:30px 14px 24px 22px}
.nav .brand{display:flex;align-items:center;gap:8px;font-size:12px;letter-spacing:.06em;color:var(--faint);margin:0 0 18px 10px}
.nav a{display:flex;align-items:center;gap:9px;padding:7px 10px;margin:1px 0;border-radius:8px;color:var(--muted);text-decoration:none;
font-size:13px;border-left:2px solid transparent;transition:background .15s,color .15s}
.nav a:hover{background:var(--surface);color:var(--ink)}
.nav a.active{background:var(--surface);color:var(--accent-ink);border-left-color:var(--accent);font-weight:600;box-shadow:var(--shadow)}
.nav .tools{margin:18px 0 0 10px}
.icon{width:18px;height:18px;flex:none;stroke:currentColor;fill:none;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
button.chip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--surface);color:var(--muted);
border-radius:8px;padding:5px 10px;font:inherit;font-size:12px;cursor:pointer}
button.chip:hover{color:var(--ink)}
.page{padding:26px 34px 72px 12px;min-width:0}
.hero{position:relative;overflow:hidden;border-radius:16px;padding:30px 34px 28px;color:var(--hero-ink);
background:radial-gradient(90% 140% at 100% 0%,rgba(75,151,238,.35) 0%,transparent 60%),linear-gradient(135deg,var(--hero-a),var(--hero-b))}
.hero::after{content:"";position:absolute;inset:0;background-image:linear-gradient(rgba(255,255,255,.04) 1px,transparent 1px),
linear-gradient(90deg,rgba(255,255,255,.04) 1px,transparent 1px);background-size:28px 28px;pointer-events:none}
.hero>*{position:relative;z-index:1}
.hero .top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}
.hero .corner{display:flex;gap:18px;font-size:12px;color:var(--hero-muted)}
.hero .corner b{color:var(--hero-ink);font-weight:600;margin-left:6px}
.hero .eyebrow{font-size:11.5px;letter-spacing:.14em;color:var(--hero-muted);text-transform:uppercase}
.hero h1{font-size:30px;line-height:1.25;margin:14px 0 14px;font-weight:680;letter-spacing:-.01em}
.hero .badges{display:flex;flex-wrap:wrap;gap:8px}
.badge{display:inline-flex;align-items:center;gap:6px;padding:3px 11px;border-radius:999px;font-size:12.5px;
background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.18);color:var(--hero-ink)}
.badge .icon{width:14px;height:14px}
.hero .body{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:28px;align-items:end}
.hero .inputs{margin-top:18px;font-size:12.5px;color:var(--hero-muted)}.hero .inputs b{color:var(--hero-ink);font-weight:550}
.hero .art{display:flex;align-items:center;gap:16px;margin-top:14px}
.hero .art svg.viz text{fill:var(--hero-ink)}.hero .art .track{stroke:rgba(255,255,255,.12)}
.hero .art .legend{color:var(--hero-muted);flex-direction:column;gap:3px;margin:0}.hero .art .legend .v{color:var(--hero-ink)}
.hero img.app{width:60px;height:60px;border-radius:14px;border:1px solid rgba(255,255,255,.2);margin-bottom:12px}
.kpis{display:grid;gap:12px;margin:16px 0 12px}
.kpis.big{grid-template-columns:repeat(4,minmax(0,1fr))}
.kpis.small{grid-template-columns:repeat(var(--n,5),minmax(0,1fr));margin-top:0}
.kpi{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;box-shadow:var(--shadow);min-width:0}
.kpi .top{display:flex;align-items:center;gap:8px;color:var(--muted);font-size:12.5px}
.kpi .top .icon{color:var(--accent);width:17px;height:17px}
.kpi .value{font-size:32px;font-weight:650;line-height:1.2;margin-top:10px;letter-spacing:-.015em;white-space:nowrap}
.kpi .value small{font-size:15px;font-weight:550;color:var(--muted);margin-left:4px;letter-spacing:0}
.kpi .note{font-size:12px;color:var(--faint);margin-top:4px}
.kpis.small .kpi{padding:12px 14px}.kpis.small .value{font-size:21px;margin-top:4px}
.seg{display:flex;gap:2px;height:6px;margin-top:12px;border-radius:999px;overflow:hidden;background:var(--grid)}
.seg span{display:block;height:100%}
section{margin-top:42px;scroll-margin-top:12px}
.section-head{display:flex;align-items:baseline;gap:12px;margin:0 0 14px;flex-wrap:wrap}
.section-head h2{font-size:20px;font-weight:680;margin:0;letter-spacing:-.005em}
.section-head .lede{color:var(--faint);font-size:13px}
h3{font-size:14.5px;font-weight:650;margin:20px 0 10px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:20px 22px;box-shadow:var(--shadow);min-width:0}
.card.sticky{position:sticky;top:20px}
.card-title{display:flex;align-items:center;gap:8px;font-weight:650;margin:0 0 12px}
.card-title .icon{color:var(--accent)}
.stack-gap>*+*{margin-top:16px}
.grid{display:grid;grid-template-columns:var(--tpl,repeat(var(--cols,2),minmax(0,1fr)));gap:16px;align-items:start}
.grid.even{align-items:stretch}.grid.even>.card{height:100%}.intro{margin:0 0 14px}
.overview p{margin:7px 0}.overview p:first-child{margin-top:0}.overview p:last-child{margin-bottom:0}
.overview p b{font-weight:620}
.table-tools{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:0 0 10px}
.table-tools input{flex:0 1 260px;min-width:0;border:1px solid var(--line);background:var(--raised);color:var(--ink);border-radius:8px;
padding:6px 10px;font:inherit;font-size:13px}
.table-wrap{overflow-x:auto}
table.data{width:100%;border-collapse:collapse;font-size:13.5px}
table.data th{text-align:left;font-weight:600;color:var(--muted);font-size:12px;padding:9px 12px;border-bottom:1px solid var(--line);
background:var(--raised);white-space:nowrap}
table.data th[data-sort]{cursor:pointer;user-select:none}
table.data th[data-sort]::after{content:"";display:inline-block;margin-left:6px;vertical-align:2px;border:4px solid transparent;
border-top-color:var(--faint);opacity:.4}
table.data th[aria-sort=ascending]::after{border-top-color:transparent;border-bottom-color:var(--accent);vertical-align:6px;opacity:1}
table.data th[aria-sort=descending]::after{border-top-color:var(--accent);opacity:1}
table.data td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
table.data tbody tr:hover td{background:var(--raised)}
table.data tr:last-child td{border-bottom:0}
table.data .num{text-align:right;white-space:nowrap}
table.data td.key{color:var(--muted);white-space:nowrap;width:1%}
table.data tr.folded{display:none}
.print-note{display:none;margin:6px 0 0;font-size:12px;color:var(--faint)}
.more{margin-top:8px;border:0;background:none;color:var(--accent-ink);font:inherit;font-size:13px;cursor:pointer;padding:4px 0}
.list{margin:4px 0;padding-left:18px}.list li{margin:5px 0}
.muted{color:var(--muted)}.faint{color:var(--faint)}
.tags{display:flex;flex-wrap:wrap;gap:6px}
.tag{display:inline-block;padding:1px 8px;border-radius:6px;background:var(--accent-soft);color:var(--accent-ink);font:12px/20px MONO}
.tag.plain{background:var(--raised);color:var(--muted);border:1px solid var(--line)}
.groups{columns:3 300px;column-gap:14px}.groups>.card{break-inside:avoid;margin:0 0 14px;display:block}
.group h4{display:flex;align-items:center;gap:8px;margin:0 0 10px;font-size:14px}
.group h4 .icon{color:var(--accent)}
.group .row{display:grid;grid-template-columns:76px minmax(0,1fr);gap:10px;padding:8px 0;border-top:1px solid var(--line);font-size:13px}
.group h4+.row{border-top:0;padding-top:0}
.group .row .k{color:var(--faint)}
figure.chart{margin:0}.stack-gap>figure.chart+figure.chart{margin-top:22px}
.chart-head{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:8px}
.chart-head b{font-size:14px;font-weight:650}.chart-head span{font-size:12px;color:var(--faint)}
svg.viz{width:100%;height:auto;display:block;overflow:visible}
svg.viz text{font-family:FONT;fill:var(--muted);font-size:12px}
svg.viz .ink{fill:var(--ink)}svg.viz .grid{stroke:var(--grid)}svg.viz .tick{fill:var(--faint);font-size:11px}
.s1{fill:var(--s1)}.s2{fill:var(--s2)}.s3{fill:var(--s3)}.s4{fill:var(--s4)}.s5{fill:var(--s5)}.s6{fill:var(--s6)}.so{fill:var(--other)}.sa{fill:var(--accent)}
.bg1{background:var(--s1)}.bg2{background:var(--s2)}.bg3{background:var(--s3)}.bg4{background:var(--s4)}.bg5{background:var(--s5)}.bg6{background:var(--s6)}.bgo{background:var(--other)}.bga{background:var(--accent)}
[data-s]{transition:opacity .15s}.dim [data-s]:not(.on){opacity:.22}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--muted);margin:2px 0 8px}
.legend span{cursor:default}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.legend .v{color:var(--faint);margin-left:5px}
.donut-wrap{display:flex;align-items:center;gap:22px;flex-wrap:wrap}
.donut-wrap .legend{flex-direction:column;gap:6px;margin:0}
.donut .track{stroke:var(--grid)}
.bars .bar{display:grid;grid-template-columns:132px minmax(0,1fr) 52px;align-items:center;gap:10px;padding:5px 0;font-size:13px}
.bars .track{height:12px;position:relative}
.bars .fill{display:block;height:100%;border-radius:0 4px 4px 0;background:var(--accent)}
.bars .val{text-align:right;color:var(--muted)}
.bars details{border-bottom:1px solid var(--line)}.bars details:last-child{border-bottom:0}
.bars summary{list-style:none;cursor:pointer}.bars summary::-webkit-details-marker{display:none}
.bars summary .name{display:flex;align-items:center;gap:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bars summary .name::before{content:"";border:4px solid transparent;border-left-color:var(--faint);flex:none;transition:transform .15s}
.bars details[open] summary .name::before{transform:rotate(90deg) translateX(2px)}
.bars details[open] .fill,.bars summary:hover .fill{background:var(--accent-ink)}
.bars .detail{padding:2px 0 12px 142px}
.views>.switch{margin-left:auto}
.switch{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.switch button{border:0;background:var(--surface);color:var(--muted);font:inherit;font-size:12.5px;padding:4px 12px;cursor:pointer}
.switch button[aria-pressed=true]{background:var(--accent-soft);color:var(--accent-ink);font-weight:600}
.views .view-bar{display:flex;justify-content:flex-end;margin-bottom:6px}
.drill{display:none}.drill.open{display:block}
.drill-head{display:flex;align-items:center;gap:10px;margin-bottom:8px;font-size:13px}
svg.viz [data-drill]{cursor:zoom-in}
.thumbs{display:grid;grid-template-columns:repeat(auto-fill,minmax(var(--min,160px),1fr));gap:14px}
.thumb{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;box-shadow:var(--shadow)}
.thumb a{display:block;background:var(--raised);cursor:zoom-in}
.thumb img{display:block;width:100%;aspect-ratio:var(--ratio,9/16);object-fit:cover}
.thumb.motion a{background:#1b1f2a}.thumb.motion img{object-fit:contain}
.thumb figcaption{padding:8px 10px;font-size:12.5px}.thumb figcaption .note{display:block;color:var(--faint);font-size:12px}
.compare{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px;box-shadow:var(--shadow)}
.compare .pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.compare figure{margin:0}.compare img{display:block;width:100%;border-radius:8px;background:var(--raised)}
.compare .pair a{display:block;cursor:zoom-in}
.compare figcaption{font-size:12.5px;color:var(--muted);margin-top:6px}
.compare .slide{display:none;position:relative;border-radius:8px;overflow:hidden}
.compare .slide img{border-radius:0}.compare .slide .top{position:absolute;inset:0;clip-path:inset(0 50% 0 0)}
.compare .slide input{width:100%;margin-top:8px}.compare.sliding .pair{display:none}.compare.sliding .slide{display:block}
.lightbox{border:0;padding:0;background:transparent;max-width:94vw;max-height:94vh}
.lightbox::backdrop{background:rgba(8,10,14,.84)}
.lightbox img{display:block;max-width:94vw;max-height:88vh;border-radius:8px}
.lightbox p{color:#e7e9ee;text-align:center;margin:8px 0 0;font-size:13px}
.callout{border:1px dashed var(--line);border-radius:var(--radius);padding:16px 20px;color:var(--muted);font-size:13px}
.callout .title{display:flex;align-items:center;gap:8px;font-weight:600;margin-bottom:6px}
.callout table{width:100%;border-collapse:collapse}
.callout td{padding:7px 12px 7px 0;border-top:1px solid var(--line);vertical-align:top}
.callout tr:first-child td{border-top:0}.callout td:first-child{color:var(--ink);width:30%;min-width:9em;word-break:break-word}.callout td.need{color:var(--faint)}
.footer{margin-top:30px;font-size:12px;color:var(--faint);word-break:break-all}
.pill{display:inline-flex;align-items:center;gap:5px;padding:1px 9px;border-radius:999px;font-size:11.5px;font-weight:600;
letter-spacing:.02em;white-space:nowrap;background:var(--raised);color:var(--muted);border:1px solid var(--line)}
.pill.judged{background:var(--accent-soft);color:var(--accent-ink);border-color:transparent}
.card.judged{border-left:3px solid var(--accent)}
.card .card-title .pill{margin-left:auto;font-weight:600}.card .card-title .by{font-size:12px;color:var(--faint);font-weight:400}
.lead{font-size:15px;line-height:1.7;margin:0 0 10px}.lead b{font-weight:650}
.flow{display:flex;flex-wrap:wrap;align-items:stretch;gap:8px;margin:12px 0 4px;counter-reset:step}
.flow .step{flex:1 1 150px;position:relative;background:var(--raised);border:1px solid var(--line);border-radius:10px;padding:10px 12px 10px 38px;font-size:13px}
.flow .step::before{counter-increment:step;content:counter(step);position:absolute;left:10px;top:10px;width:20px;height:20px;border-radius:50%;
background:var(--accent);color:#fff;font-size:11.5px;font-weight:700;display:flex;align-items:center;justify-content:center}
.flow .step b{display:block;font-size:13.5px;margin-bottom:2px}.flow .step span{color:var(--muted)}
.flow .loop{flex:0 0 100%;font-size:12px;color:var(--faint);text-align:right}
.swatches{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0}
.swatch{display:flex;flex-direction:column;width:68px;font:11.5px/1.4 MONO;color:var(--muted)}
.swatch i{display:block;height:38px;border-radius:8px;border:1px solid rgba(0,0,0,.08);margin-bottom:4px;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.swatches.wide{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:6px}.swatch.wide{width:auto}.swatch.wide i{height:26px}
.prompt{position:relative;background:var(--raised);border:1px solid var(--line);border-radius:10px;padding:12px 14px 12px;margin:8px 0 0;
font:12.5px/1.65 MONO;white-space:pre-wrap;word-break:break-word}
.prompt .label{display:block;font:600 11.5px/1.4 FONT;color:var(--faint);margin-bottom:4px}
.prompt .label:first-child{min-height:22px}.prompt button{position:absolute;top:8px;right:8px}
.facts{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:8px 16px;margin:4px 0 8px}
.facts div{font-size:12px;color:var(--faint)}.facts b{display:block;font-size:17px;font-weight:650;color:var(--ink);font-variant-numeric:tabular-nums}
a.source{color:var(--accent-ink);text-decoration:none}a.source:hover{text-decoration:underline}
.hero .tagline{font-size:16px;line-height:1.65;margin:0 0 16px;max-width:38em;color:var(--hero-ink)}
.hero .phones{display:flex;gap:12px;align-items:center}
.hero .phones a{display:block;cursor:zoom-in;border-radius:14px;overflow:hidden;border:1px solid rgba(255,255,255,.22);box-shadow:0 10px 28px rgba(0,0,0,.35)}
.hero .phones img{display:block;width:108px;aspect-ratio:9/17;object-fit:cover}
.hero.report{padding:24px 30px 24px 34px}.hero.report .body{align-items:center}.hero.report h1{margin:10px 0 10px}.hero.report .art{margin-top:14px}
.hero.report+section{margin-top:22px}
.answers{display:grid;grid-template-columns:repeat(var(--cols,3),minmax(0,1fr));gap:14px}
.answers .card{height:100%}.answers .card p{margin:0}
.no{display:inline-block;color:var(--accent);font-variant-numeric:tabular-nums;margin-right:9px}
.appendix-head{margin-top:64px;padding-top:26px;border-top:2px solid var(--line)}.appendix-head h2{font-size:22px}
.appendix-head p{margin:0;color:var(--muted)}section.appendix h2{font-size:17px}section.appendix{margin-top:34px}
.nav .group-label{display:block;font-size:11.5px;letter-spacing:.06em;color:var(--faint);margin:16px 0 4px 12px;padding:0;border:0}
.nav a.group-label:hover,.nav a.group-label.active{background:none;box-shadow:none}
.notice{border:1px solid var(--s4);border-left-width:4px;border-radius:var(--radius);background:var(--surface);padding:16px 20px;box-shadow:var(--shadow)}
.notice b.title{display:block;font-size:16px;margin-bottom:6px}.notice ol{margin:8px 0 0;padding-left:20px}.notice li{margin:5px 0}
.notice code{font:12.5px/1.6 MONO;background:var(--raised);padding:1px 6px;border-radius:5px;word-break:break-all}
.points{display:grid;grid-template-columns:repeat(auto-fit,minmax(var(--min,250px),1fr));gap:12px}
.point{background:var(--raised);border:1px solid var(--line);border-radius:10px;padding:12px 14px;font-size:13.5px}
.point b{display:block;font-size:14px;margin-bottom:3px}.point b .amount{float:right;margin-left:8px}.point span.d{color:var(--muted)}
.amount{color:var(--accent-ink);font-weight:600;font-size:12.5px;font-variant-numeric:tabular-nums}
.verdicts .card ul{margin:0;padding:0;list-style:none}.verdicts li{padding:10px 0;border-top:1px solid var(--line)}
.verdicts li:first-child{border-top:0;padding-top:0}.verdicts li b{display:block}.verdicts li span{color:var(--muted);font-size:13.5px}
.verdicts .good{border-top:3px solid var(--s3)}.verdicts .weak-points{border-top:3px solid var(--s2)}.verdicts .take{border-top:3px solid var(--accent)}
figure.loop{margin:0;container-type:inline-size}
.loop-tools{display:flex;gap:8px}
.loop-legend{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:12.5px;color:var(--muted);margin:0 0 10px}
.loop-legend i{display:inline-block;width:20px;height:3px;border-radius:2px;margin-right:7px;vertical-align:3px;background:var(--c)}
.loop .core,.loop .back{--c:var(--accent)}.loop .enter{--c:var(--faint)}.loop .return,.loop .produce{--c:var(--s3)}
.loop .consume{--c:var(--s2)}.loop .pay{--c:var(--s4)}.loop .resource{--c:var(--accent)}.loop .play{--c:var(--s3)}.loop .sink{--c:var(--s2)}.loop .outer{--c:var(--faint)}
.loop-svg.for-narrow{display:none;max-width:440px;margin:0 auto}
@container (max-width:760px){.loop-svg.for-wide{display:none}.loop-svg.for-narrow{display:block}}
.link path{fill:none;stroke:var(--c);stroke-linecap:round}.link .base{stroke-width:1.6;opacity:.42}.link .run{stroke-width:3.6;animation:run 3s linear infinite}
.link.core .base{stroke-width:2.4;opacity:.35}.link.core .run{stroke-width:5}.link.back .base{stroke-dasharray:5 5}
marker.head path{fill:var(--c);stroke:none}.chevron{fill:none;stroke:var(--accent);stroke-width:2.6;stroke-linecap:round;stroke-linejoin:round}
.loop .node{cursor:pointer;outline:none}.loop .node rect{fill:var(--surface);stroke:var(--c);stroke-width:1.5}
.loop .node.core rect,.loop .node.resource rect{fill:var(--accent-soft)}.loop .node.pay rect{stroke-width:2.4}
.loop .node:focus-visible rect,.loop .node:hover rect,.loop .node.on rect{stroke-width:3}
.loop svg.viz .name{fill:var(--ink);font-weight:600}.loop svg.viz .node .amount{fill:var(--accent-ink);font-size:12px}.loop svg.viz.for-narrow .node .amount{font-size:9.5px}
.loop svg.viz .badge-no{fill:#fff;font-size:11px;font-weight:700}.badge-dot{fill:var(--accent)}
.loop svg.viz .center{fill:var(--ink);font-size:18px;font-weight:650}.loop svg.viz .column{fill:var(--faint);font-size:inherit;font-weight:600}
.loop svg.viz .link-label{paint-order:stroke;stroke:var(--surface);stroke-width:4px}
.loop svg.viz .node .name{font-size:13.5px}.loop svg.viz.for-narrow .node .name{font-size:11.5px}
.loop svg .node,.loop svg .link{transition:opacity .15s}.loop.pick svg .node:not(.on),.loop.pick svg .link:not(.on){opacity:.16}
.loop.pick .link.core{opacity:.4!important}.loop.pick .link.on .base{opacity:.9}.loop.paused .run{animation-play-state:paused}
.loop-notes{background:var(--raised);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin-top:12px;min-height:92px;font-size:13.5px}
.loop-note{display:none}.loop-note.on{display:block}.loop-note p{margin:4px 0}.loop-note ul{margin:4px 0 0;padding-left:18px}.loop-note li{margin:2px 0}
.loop-note-head{display:flex;align-items:center;gap:10px}.loop-note[data-note=""]{color:var(--faint)}
.loop-notes,.loop-tools{display:none}.js .loop-notes{display:block}.js .loop-tools{display:flex}
.loop-table{margin-top:12px}.loop-table .table-block+.table-block{margin-top:14px}.js .loop-table{display:none}.js .loop.text .loop-table{display:block}
@keyframes run{from{stroke-dashoffset:100}to{stroke-dashoffset:0}}
.js .grow{transform-box:fill-box;transform-origin:left center;animation:grow .7s cubic-bezier(.2,.7,.2,1) both}
.js .fade{animation:fade .6s ease both}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes fade{from{opacity:0}to{opacity:1}}
@media (max-width:1180px){.hero .phones a:nth-child(3){display:none}.kpis.big{grid-template-columns:repeat(2,minmax(0,1fr))}.kpis.small{grid-template-columns:repeat(var(--half,3),minmax(0,1fr))}}
@media (max-width:1100px){.layout{display:block}.card.sticky{position:static}
.nav{position:sticky;top:0;z-index:5;height:auto;display:flex;align-items:center;gap:2px;overflow-x:auto;padding:8px 12px;
background:var(--bg);border-bottom:1px solid var(--line)}
.nav .brand{display:none}.nav a.group-label{margin:0 2px 0 10px;padding:6px 0}.nav a{white-space:nowrap;margin:0;border-left:0;padding:6px 10px}.nav a .icon{display:none}
.nav .tools{margin:0 0 0 auto}.nav .tools span{display:none}.page{padding:16px 14px 56px}.grid{--cols:1!important;--tpl:minmax(0,1fr)!important}}
@media (max-width:900px){.answers{--cols:1!important}}
@media (max-width:640px){.hero,.hero.report{padding:22px 18px}.hero.report .art{display:block;margin-top:14px}.hero .phones img{width:92px}.hero .corner{gap:12px}
.hero h1{font-size:23px}.hero .body{grid-template-columns:1fr}.hero .art{display:none}
.kpis.big,.kpis.small{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.kpi{padding:12px 14px}.kpi .value{font-size:24px}.card{padding:16px 14px}.bars .bar{grid-template-columns:92px minmax(0,1fr) 44px}
.bars .detail{padding-left:0}.compare .pair{grid-template-columns:1fr}.groups{columns:1}
.group .row{grid-template-columns:64px minmax(0,1fr)}.table-tools{flex-wrap:wrap}}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}.js .grow,.js .fade{animation:none}.link .run{display:none}.js [data-loop-pause]{display:none}}
@media print{@page{size:A4;margin:13mm 11mm}.prompt button{display:none}:root{color-scheme:light}body{background:#fff;font-size:11.5px}
.layout{display:block}.nav,.progress,.switch,.table-tools,.more,button.chip,.drill-head{display:none!important}.page{padding:0}
.hero{-webkit-print-color-adjust:exact;print-color-adjust:exact}.card,.kpi,.thumb,.compare{box-shadow:none;border-color:#d7d7d7}
section{margin-top:20px}.card,.kpi,figure.chart,.thumb,.compare,table.data tr,.group{break-inside:avoid}.section-head,h3{break-after:avoid}
.grid{--cols:1!important;--tpl:minmax(0,1fr)!important}.grid.even{--tpl:repeat(2,minmax(0,1fr))!important;gap:10px}.grid.verdicts,.grid.sheets{--tpl:repeat(3,minmax(0,1fr))!important;gap:10px}
.kpis.big{grid-template-columns:repeat(4,1fr)}.kpi{padding:11px 13px}.kpi .value{font-size:21px}.kpi .value small{font-size:12px}
.card{padding:13px 15px}.points{grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}.even .points{grid-template-columns:minmax(0,1fr)}
.thumbs{grid-template-columns:repeat(6,minmax(0,1fr));gap:8px}.appendix .thumbs{grid-template-columns:repeat(9,minmax(0,1fr));gap:6px}
.appendix .grid.compares{--tpl:repeat(3,minmax(0,1fr))!important}.thumb figcaption{padding:4px 6px;font-size:9.5px}.thumb figcaption .note{font-size:9px}
table.data{font-size:11px}table.data td,table.data th{padding:5px 8px}table.data.long tbody tr:nth-child(n+LONG){display:none}.print-note{display:block}.kpis.small{grid-template-columns:repeat(var(--n,5),minmax(0,1fr))}
table.data tr.folded{display:table-row}.views .view{display:block!important}.drill{display:none!important}
.js .loop-notes,.js .loop-tools,.link .run{display:none}.js .loop-table{display:block}
.loop .loop-svg.for-wide{display:block}.loop .loop-svg.for-narrow{display:none}.answers{--cols:3!important}.appendix-head{break-before:page}
.js .grow,.js .fade{animation:none}a{color:inherit;text-decoration:none}.card.sticky{position:static}}
""".replace("LONG", str(PRINTED_ROWS + 1)).replace("DARK", _DARK).replace("FONT", FONT).replace("MONO", MONO)

SCRIPT = r"""
(function(){
var root=document.documentElement;root.classList.add('js');
var reduce=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
var $=function(s,el){return [].slice.call((el||document).querySelectorAll(s));};
// Theme: the system setting, or the reader's last choice.
try{var saved=localStorage.getItem('grea-theme');if(saved)root.setAttribute('data-theme',saved);}catch(e){}
$('button[data-theme-toggle]').forEach(function(b){b.addEventListener('click',function(){
var t=root.getAttribute('data-theme'),dark=t?t==='dark':matchMedia('(prefers-color-scheme: dark)').matches,next=dark?'light':'dark';
root.setAttribute('data-theme',next);try{localStorage.setItem('grea-theme',next);}catch(e){}});});
// Figures roll up once; bars grow in when their chart comes into view.
function finish(){$('[data-count]').forEach(function(el){el.textContent=el.getAttribute('data-text');});}
if(!reduce&&window.requestAnimationFrame){var nodes=$('[data-count]'),t0=null;
var step=function(t){if(t0===null)t0=t;var p=Math.min(1,(t-t0)/1000),k=1-Math.pow(1-p,3);
nodes.forEach(function(el){var v=parseFloat(el.getAttribute('data-count')),d=+el.getAttribute('data-decimals')||0;
el.textContent=p<1?(v*k).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):el.getAttribute('data-text');});
if(p<1)requestAnimationFrame(step);};requestAnimationFrame(step);}
window.addEventListener('beforeprint',finish);
if(!reduce&&'IntersectionObserver' in window){var io=new IntersectionObserver(function(list){list.forEach(function(en){if(!en.isIntersecting)return;
$('[data-grow]',en.target).forEach(function(el,i){el.classList.add('grow');el.style.animationDelay=(i*18)+'ms';});
$('.donut,.treemap',en.target).forEach(function(el){el.classList.add('fade');});io.unobserve(en.target);});},{threshold:.15});
$('figure.chart').forEach(function(f){io.observe(f);});}
// Linked highlighting: a legend entry or a mark lights up its series and dims the rest.
$('figure.chart').forEach(function(f){$('[data-s]',f).forEach(function(el){el.addEventListener('mouseenter',function(){var s=el.getAttribute('data-s');
f.classList.add('dim');$('[data-s]',f).forEach(function(o){o.classList.toggle('on',o.getAttribute('data-s')===s);});});
el.addEventListener('mouseleave',function(){f.classList.remove('dim');});});});
// Treemap: a tile opens the breakdown of its bundle.
$('[data-drill]').forEach(function(tile){tile.addEventListener('click',function(){var fig=tile.closest('figure');var d=document.getElementById(tile.getAttribute('data-drill'));
if(!d)return;$('.drill',fig).forEach(function(x){x.classList.remove('open');});d.classList.add('open');$('.top-level',fig).forEach(function(x){x.style.display='none';});});});
$('[data-drill-back]').forEach(function(b){b.addEventListener('click',function(){var fig=b.closest('figure');$('.drill',fig).forEach(function(x){x.classList.remove('open');});
$('.top-level',fig).forEach(function(x){x.style.display='';});});});
// Reading progress and the current section in the navigation.
var bar=document.querySelector('.progress'),links=$('.nav a[href^="#"]');
var secs=links.map(function(a){return document.getElementById(a.getAttribute('href').slice(1));}).filter(Boolean);
function onScroll(){var h=document.documentElement,max=h.scrollHeight-h.clientHeight;if(bar)bar.style.width=(max>0?h.scrollTop/max*100:0)+'%';
var cur=secs[0];secs.forEach(function(s){if(s.getBoundingClientRect().top<140)cur=s;});
links.forEach(function(a){a.classList.toggle('active',!!cur&&a.getAttribute('href')==='#'+cur.id);});}
window.addEventListener('scroll',onScroll,{passive:true});onScroll();
// Tables: sort by a header, search, fold long tables.
$('table.data').forEach(function(table){var body=table.tBodies[0];if(!body)return;
var rows=[].slice.call(body.rows),limit=+table.getAttribute('data-fold')||0,open=false,query='',more=null;
function render(){var shown=0;rows.forEach(function(r){var hit=!query||r.textContent.toLowerCase().indexOf(query)>=0;
r.style.display=hit?'':'none';if(hit){shown++;r.classList.toggle('folded',!open&&!query&&!!limit&&shown>limit);}});
if(more){more.style.display=limit&&!query&&rows.length>limit?'':'none';more.textContent=open?'收起':'展开其余 '+(rows.length-limit)+' 行';}}
if(limit&&rows.length>limit){more=document.createElement('button');more.className='more';more.type='button';
table.parentNode.parentNode.appendChild(more);more.addEventListener('click',function(){open=!open;render();});}
var search=document.querySelector('input[data-search="'+table.id+'"]');
if(search)search.addEventListener('input',function(){query=search.value.trim().toLowerCase();render();});
[].slice.call(table.tHead.rows[0].cells).forEach(function(th,i){if(!th.hasAttribute('data-sort'))return;
th.addEventListener('click',function(){var asc=th.getAttribute('aria-sort')!=='ascending',num=th.getAttribute('data-sort')==='num';
[].slice.call(th.parentNode.cells).forEach(function(c){c.removeAttribute('aria-sort');});th.setAttribute('aria-sort',asc?'ascending':'descending');
rows.sort(function(a,b){var x=a.cells[i].textContent,y=b.cells[i].textContent;
if(num){x=parseFloat(x.replace(/[^0-9.\-]/g,''))||0;y=parseFloat(y.replace(/[^0-9.\-]/g,''))||0;}
return (x>y?1:x<y?-1:0)*(asc?1:-1);});rows.forEach(function(r){body.appendChild(r);});render();});});render();});
// View switches: one view at a time.
$('.views').forEach(function(box){var vs=$(':scope>.view',box);if(vs.length<2)return;var sw=document.createElement('div');sw.className='switch';
vs.forEach(function(v,i){var b=document.createElement('button');b.type='button';b.textContent=v.getAttribute('data-label');b.setAttribute('aria-pressed',i===0);
b.addEventListener('click',function(){vs.forEach(function(w,j){w.style.display=j===i?'':'none';});[].slice.call(sw.children).forEach(function(c,j){c.setAttribute('aria-pressed',j===i);});});
sw.appendChild(b);v.style.display=i===0?'':'none';$('.view-title',v).forEach(function(t){t.style.display='none';});});
var holder=box.querySelector('.view-bar')||box;holder.insertBefore(sw,holder.firstChild);});
// Pictures open large; a comparison can slide.
var dlg=document.querySelector('dialog.lightbox');
$('a[data-zoom]').forEach(function(a){a.addEventListener('click',function(ev){if(!dlg||!dlg.showModal)return;ev.preventDefault();
dlg.querySelector('img').src=a.getAttribute('href');dlg.querySelector('p').textContent=a.getAttribute('data-caption')||'';dlg.showModal();});});
if(dlg)dlg.addEventListener('click',function(){dlg.close();});
// Prompts copy to the clipboard.
$('button[data-copy]').forEach(function(b){b.addEventListener('click',function(){var box=b.closest('.prompt'),text=box?box.getAttribute('data-text'):'';
var done=function(){var old=b.textContent;b.textContent='已复制';setTimeout(function(){b.textContent=old;},1400);};
if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(text).then(done,function(){});}
else{var area=document.createElement('textarea');area.value=text;document.body.appendChild(area);area.select();try{document.execCommand('copy');done();}catch(e){}area.remove();}});});
// Loop diagrams: a node lights up its links and opens its note; a click keeps it.
$('figure.loop').forEach(function(f){var kept='';
function show(id){var near={};near[id]=1;f.classList.toggle('pick',!!id);
$('.link[data-from]',f).forEach(function(l){var a=l.getAttribute('data-from'),b=l.getAttribute('data-to'),on=!!id&&(a===id||b===id);
l.classList.toggle('on',on);if(on){near[a]=1;near[b]=1;}});
$('.node',f).forEach(function(n){n.classList.toggle('on',!!id&&!!near[n.getAttribute('data-node')]);});
$('.loop-note',f).forEach(function(n){n.classList.toggle('on',n.getAttribute('data-note')===id);});}
$('.node',f).forEach(function(n){var id=n.getAttribute('data-node');
n.addEventListener('mouseenter',function(){show(id);});n.addEventListener('mouseleave',function(){show(kept);});
n.addEventListener('focus',function(){show(id);});n.addEventListener('blur',function(){show(kept);});
var keep=function(ev){ev.stopPropagation();kept=kept===id?'':id;show(kept);};
n.addEventListener('click',keep);n.addEventListener('keydown',function(ev){if(ev.key==='Enter'||ev.key===' '){ev.preventDefault();keep(ev);}});});
$('svg',f).forEach(function(s){s.addEventListener('click',function(){kept='';show('');});});
$('[data-loop-pause]',f).forEach(function(b){b.addEventListener('click',function(){b.textContent=f.classList.toggle('paused')?'播放动画':'暂停动画';});});
$('[data-loop-text]',f).forEach(function(b){b.addEventListener('click',function(){b.setAttribute('aria-pressed',f.classList.toggle('text'));});});});
$('.compare').forEach(function(c){var t=c.querySelector('[data-slide]'),r=c.querySelector('input[type=range]'),top=c.querySelector('.slide .top');
if(t)t.addEventListener('click',function(){c.classList.toggle('sliding');t.setAttribute('aria-pressed',c.classList.contains('sliding'));});
if(r&&top)r.addEventListener('input',function(){top.style.clipPath='inset(0 '+(100-r.value)+'% 0 0)';});});
})();
"""

ICONS = {
    "package": '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
    "cloud": '<path d="M7 18a4.5 4.5 0 0 1-.6-8.96A6 6 0 0 1 18 9a4 4 0 0 1-.5 9z"/>',
    "code": '<path d="m8 8-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
    "message": '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 10h8M8 13h5"/>',
    "config": '<path d="M5 4h10l4 4v12H5z"/><path d="M15 4v4h4M8 12h8M8 16h6"/>',
    "prefab": '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><path d="M17 13.5v7M13.5 17h7"/>',
    "spine": '<circle cx="12" cy="5" r="2"/><path d="M12 7v6M12 13l-4 7M12 13l4 7M7 10h10"/>',
    "audio": '<path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/>',
    "image": '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><circle cx="9" cy="10" r="1.8"/><path d="m4 18 5-5 4 4 3-3 4 4"/>',
    "network": '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c3 3.2 3 13.8 0 17M12 3.5c-3 3.2-3 13.8 0 17"/>',
    "platform": '<rect x="6" y="2.5" width="12" height="19" rx="2.5"/><path d="M10.5 18.5h3"/>',
    "library": '<path d="M5 4h4v16H5zM10 4h4v16h-4z"/><path d="m15.5 5 3.8-1 3.2 15.5-3.8 1z"/>',
    "engine": '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M21.5 12h-3M5.5 12h-3M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1M18.7 18.7l-2.1-2.1M7.4 7.4 5.3 5.3"/>',
    "layers": '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/>',
    "chart": '<path d="M4 20V4M4 20h16"/><path d="M8 16v-5M12 16V8M16 16v-8"/>',
    "shield": '<path d="M12 3 5 6v6c0 4.2 3 7.6 7 9 4-1.4 7-4.8 7-9V6z"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8h.01"/>',
    "grid": '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
    "moon": '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    "compare": '<rect x="3" y="5" width="8" height="14" rx="1.5"/><rect x="13" y="5" width="8" height="14" rx="1.5"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "loop": '<path d="M4 12a8 8 0 0 1 13.7-5.6L20 9"/><path d="M20 4v5h-5"/><path d="M20 12a8 8 0 0 1-13.7 5.6L4 15"/><path d="M4 20v-5h5"/>',
    "trend": '<path d="M4 18 10 12l4 4 6-8"/><path d="M15 8h5v5"/>',
    "coin": '<ellipse cx="12" cy="7" rx="7" ry="3"/><path d="M5 7v5c0 1.7 3.1 3 7 3s7-1.3 7-3V7"/><path d="M5 12v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/>',
    "palette": '<path d="M12 3.5a8.5 8.5 0 1 0 0 17c1.2 0 1.8-.8 1.8-1.7 0-1.3-1-1.6-1-2.6 0-.9.7-1.6 1.6-1.6H17a3.5 3.5 0 0 0 3.5-3.5c0-4.3-3.8-7.6-8.5-7.6z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10" cy="7.5" r="1"/><circle cx="14.5" cy="7.5" r="1"/>',
    "star": '<path d="m12 3.5 2.6 5.4 5.9.8-4.3 4.1 1 5.9-5.2-2.8-5.2 2.8 1-5.9L3.5 9.7l5.9-.8z"/>',
    "people": '<circle cx="9" cy="8" r="3"/><path d="M3.5 19c.4-3.4 2.6-5.2 5.5-5.2s5.1 1.8 5.5 5.2"/><path d="M15.5 5.3a3 3 0 0 1 0 5.4M17.3 14.3c1.8.7 2.9 2.3 3.2 4.7"/>',
    "target": '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r=".8"/>',
}


def icon(name):
    return f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{ICONS.get(name, ICONS["info"])}</svg>'


def assets():
    """Files every report folder carries, path -> bytes."""
    return {CSS: STYLE.encode(), JS: SCRIPT.encode()}


def e(value):
    return html.escape("" if value is None else str(value))


def size(value):
    if value is None:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024


def size_parts(value):
    """(number, unit) of a size, for a large figure with a small unit."""
    number, _, unit = size(value).partition(" ")
    return number, unit


def compact(value):
    if value is None:
        return "—"
    return f"{value / 1_000_000:.1f}M" if value >= 1_000_000 else f"{value:,}"


def counted(text):
    """A figure that rolls up when the page opens; its final text is already in the HTML."""
    number = str(text).replace(",", "")
    try:
        value = float(number)
    except ValueError:
        return e(text)
    decimals = len(number.split(".")[1]) if "." in number else 0
    return f'<span data-count="{value:g}" data-decimals="{decimals}" data-text="{e(text)}">{e(text)}</span>'


def slot(index):
    return f"s{index + 1}" if index < SLOTS else "so"


# -- page and layout ------------------------------------------------------------------------------------------------


def page(title, nav, body):
    """index.html. ``nav``: [(section id, title, icon name)]; an entry without an icon heads the group below it."""
    links = "".join(f'<a href="#{e(anchor)}">{icon(name)}<span>{e(label)}</span></a>' if name else
                    f'<a class="group-label" href="#{e(anchor)}">{e(label)}</a>' for anchor, label, name in nav)
    tools = (f'<div class="tools"><button class="chip" type="button" data-theme-toggle title="切换深色和浅色">{icon("moon")}'
             '<span>深色 / 浅色</span></button></div>')
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark">'
            f'<title>{e(title)}</title><link rel="stylesheet" href="{CSS}"></head><body><div class="progress"></div>'
            f'<div class="layout"><nav class="nav" aria-label="章节"><div class="brand">{icon("chart")}GREA 分析报告</div>{links}{tools}</nav>'
            f'<main class="page">{body}</main></div><dialog class="lightbox"><img alt=""><p></p></dialog>'
            f'<script src="{JS}"></script></body></html>\n')


def section(anchor, title, body, lede=None, cls="", number=""):
    lede = f'<span class="lede">{e(lede)}</span>' if lede else ""
    number = f'<span class="no">{e(number)}</span>' if number else ""
    return (f'<section id="{e(anchor)}" class="{e(cls)}"><div class="section-head"><h2>{number}{e(title)}</h2>{lede}</div>'
            f"{body}</section>")


def part_head(anchor, title, text):
    """The heading of a part of the page, such as the technical appendix."""
    return f'<section id="{e(anchor)}" class="appendix-head"><div class="section-head"><h2>{e(title)}</h2></div><p>{e(text)}</p></section>'


def hero(title, badges, corner, inputs="", art="", picture=None, eyebrow="GREA · 技术统计", tagline=None, cls=""):
    """The page head. ``badges``: [(icon name, text)]; ``corner``: [(label, value)]; ``inputs``: one line; ``art``: a
    figure or the phones; ``picture``: a path below assets/; ``tagline``: one sentence under the title."""
    corner = "".join(f"<div>{e(label)}<b>{e(value)}</b></div>" for label, value in corner if value)
    badges = "".join(f'<span class="badge">{icon(name)}{e(text)}</span>' for name, text in badges if text)
    picture = f'<img class="app" alt="" src="{e(picture)}">' if picture else ""
    inputs = f'<div class="inputs">输入 <b>{e(inputs)}</b></div>' if inputs else ""
    tagline = f'<p class="tagline">{e(tagline)}</p>' if tagline else ""
    return (f'<header class="{e(f'hero {cls}'.strip())}"><div class="top"><div class="eyebrow">{e(eyebrow)}</div><div class="corner">{corner}</div>'
            f'</div><div class="body"><div>{picture}<h1>{e(title)}</h1>{tagline}<div class="badges">{badges}</div>{inputs}</div>'
            f'<div class="art">{art}</div></div></header>')


def phones(entries):
    """Up to three screens for the page head: [dict(src, full, caption)]."""
    return '<div class="phones">' + "".join(
        f'<a href="{e(row["full"])}" data-zoom data-caption="{e(row["caption"])}"><img alt="{e(row["caption"])}" src="{e(row["src"])}"></a>'
        for row in entries[:3]) + "</div>" if entries else ""


def kpi(label, value, unit="", note=None, icon_name="info", parts=None):
    """One metric card. ``value`` is the number as text; ``parts``: [(label, number)] drawn as a thin split bar,
    the first in the accent colour and the rest in the categorical slots (a last "其他" in grey)."""
    figure = counted(value) + (f"<small>{e(unit)}</small>" if unit else "")
    bar = ""
    parts = [(name, number) for name, number in (parts or []) if number]
    if len(parts) > 1:
        total = sum(number for _, number in parts)
        spans = []
        for index, (name, number) in enumerate(parts):
            cls = "bga" if index == 0 else "bgo" if name == "其他" else f"bg{index + 1}"
            spans.append(f'<span class="{cls}" style="width:{number / total * 100:.2f}%" title="{e(name)} {number / total:.0%}"></span>')
        bar = ('<div class="seg" role="img" aria-label="' + e("，".join(f"{name} {number / total:.0%}" for name, number in parts))
               + '">' + "".join(spans) + "</div>")
    note = f'<div class="note">{e(note)}</div>' if note else ""
    return (f'<div class="kpi"><div class="top">{icon(icon_name)}<span>{e(label)}</span></div>'
            f'<div class="value">{figure}</div>{note}{bar}</div>')


def kpis(cards, big=False):
    cards = [card for card in cards if card]
    if not cards:
        return ""
    # One row on wide screens and in print, two even rows on medium screens.
    count = min(len(cards), 6)
    style = "" if big else f' style="--n:{count};--half:{math.ceil(count / 2)}"'
    return f'<div class="kpis {"big" if big else "small"}"{style}>' + "".join(cards) + "</div>"


def card(body, title=None, icon_name=None, cls=""):
    head = f'<div class="card-title">{icon(icon_name) if icon_name else ""}<span>{e(title)}</span></div>' if title else ""
    return f'<div class="card {cls}">{head}{body}</div>'


def grid(*blocks, cols=2, widths=None, even=False):
    """Blocks side by side; ``widths`` such as (3, 2) gives the columns' shares; ``even`` makes the cards of a row the
    same height. Narrow screens and print use one column."""
    shown = [(block, share) for block, share in zip(blocks, widths or [1] * len(blocks)) if block]
    if widths and len(shown) > 1:
        template = " ".join(f"minmax(0,{share}fr)" for _, share in shown)
        return f'<div class="grid{" even" if even else ""}" style="--tpl:{template}">' + "".join(block for block, _ in shown) + "</div>"
    return f'<div class="grid{" even" if even else ""}" style="--cols:{min(cols, len(shown)) or 1}">' + "".join(block for block, _ in shown) + "</div>"


def stack(*blocks):
    return '<div class="stack-gap">' + "".join(block for block in blocks if block) + "</div>"


def items(lines):
    return '<ul class="list">' + "".join(f"<li>{e(line)}</li>" for line in lines) + "</ul>"


def tags(values, plain=False):
    return '<div class="tags">' + "".join(f'<span class="tag{" plain" if plain else ""}">{e(value)}</span>' for value in values) + "</div>"


def data_table(head, rows, numeric=(), key_column=False, sortable=True, search=None, fold=0, table_id="table"):
    """A table of already escaped cells. ``numeric``: right-aligned number columns, sorted as numbers. ``search``: a
    placeholder for a filter box; ``fold``: rows shown before "show more" (the HTML always holds every row)."""
    cells = "".join(
        f'<th{" class=num" if index in numeric else ""}{(" data-sort=num" if index in numeric else " data-sort=text") if sortable else ""}>{e(name)}</th>'
        for index, name in enumerate(head))
    body = "".join("<tr>" + "".join(
        f'<td class="num">{cell}</td>' if index in numeric else
        f'<td class="key">{cell}</td>' if key_column and index == 0 else f"<td>{cell}</td>"
        for index, cell in enumerate(row)) + "</tr>" for row in rows)
    tools = (f'<div class="table-tools"><input type="search" placeholder="{e(search)}" data-search="{e(table_id)}" aria-label="{e(search)}">'
             f'<span class="faint">{len(rows):,} 行</span></div>') if search else ""
    long = len(rows) > LONG_TABLE
    note = f'<p class="print-note">打印版只列前 {PRINTED_ROWS} 行，全部 {len(rows):,} 行见网页版。</p>' if long else ""
    fold_attr = f' data-fold="{fold}"' if fold and len(rows) > fold else ""
    return (f'<div class="table-block">{tools}<div class="table-wrap"><table class="data{" long" if long else ""}" id="{e(table_id)}"{fold_attr}>'
            f'<thead><tr>{cells}</tr></thead><tbody>{body}</tbody></table></div>{note}</div>')


def callout(title, rows):
    """A low-key box: ``rows`` [(item, reason, what to give)]."""
    body = "".join(f'<tr><td>{e(item)}</td><td>{e(reason)}</td><td class="need">{e(need)}</td></tr>' for item, reason, need in rows)
    return (f'<div class="callout"><div class="title">{icon("info")}<span>{e(title)}</span></div>'
            f'<div class="table-wrap"><table>{body}</table></div></div>')


def groups(entries):
    """Grouped cards: [(title, icon name, [(key, value html)])]."""
    body = "".join(f'<div class="card group"><h4>{icon(icon_name)}<span>{e(title)}</span></h4>'
                   + "".join(f'<div class="row"><span class="k">{e(key)}</span><span>{value}</span></div>' for key, value in rows)
                   + "</div>" for title, icon_name, rows in entries if rows)
    return f'<div class="groups">{body}</div>'


# -- charts ---------------------------------------------------------------------------------------------------------


def chart_head(title, unit=None, extra=""):
    return f'<div class="chart-head"><b>{e(title)}</b>{extra}<span>{e("单位：" + unit if unit else "")}</span></div>'


def legend(names, values=None, other_last=False):
    out = []
    for index, name in enumerate(names):
        cls = "bgo" if (other_last and index == len(names) - 1) or index >= SLOTS else f"bg{index + 1}"
        value = f'<span class="v">{e(values[index])}</span>' if values else ""
        out.append(f'<span data-s="{index}"><i class="{cls}"></i>{e(name)}{value}</span>')
    return '<div class="legend">' + "".join(out) + "</div>"


def _ticks(top, count=4):
    if top <= 0:
        return [0]
    raw = top / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(factor * power for factor in (1, 2, 2.5, 5, 10) if factor * power >= raw)
    return [step * index for index in range(int(math.ceil(top / step - 1e-9)) + 1)]


def _tick_text(value):
    return f"{value / 1000:g}K" if value >= 10_000 else f"{value:,g}"


def _bar(x, y, width, height, cls, rounded=True, tip="", series=None):
    if width <= 0:
        return ""
    r = min(4, width / 2, height / 2) if rounded else 0
    title = f"<title>{e(tip)}</title>" if tip else ""
    data = f' data-s="{series}"' if series is not None else ""
    if not r:
        return f'<rect class="{cls}"{data} data-grow x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height}">{title}</rect>'
    end = x + width
    return (f'<path class="{cls}"{data} data-grow d="M{x:.1f},{y:.1f}H{end - r:.1f}A{r:.1f},{r:.1f} 0 0 1 {end:.1f},{y + r:.1f}'
            f'V{y + height - r:.1f}A{r:.1f},{r:.1f} 0 0 1 {end - r:.1f},{y + height:.1f}H{x:.1f}Z">{title}</path>')


def stacked_chart(title, unit, parts, rows, other=True, value_text=None, label_width=88, width=520, head=True):
    """Horizontal stacked bars. ``parts``: names in fixed order, the last one "other" when ``other``;
    ``rows``: [(label, [value per part])]."""
    value_text = value_text or (lambda value: f"{value:,.0f}")
    rows = [(label, values) for label, values in rows if sum(values)]
    if not rows:
        return ""
    classes = [slot(i) for i in range(len(parts))]
    if other:
        classes[-1] = "so"
    row_height, bar = 30, 14
    plot_left, plot_right = label_width, width - 76
    top = max(sum(values) for _, values in rows)
    ticks = _ticks(top)
    scale = (plot_right - plot_left) / (ticks[-1] or 1)
    height = len(rows) * row_height + 26
    body = []
    for tick in ticks:
        x = plot_left + tick * scale
        body.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="2" y2="{height - 22}"/>'
                    f'<text class="tick" x="{x:.1f}" y="{height - 6}" text-anchor="middle">{e(_tick_text(tick) if unit != "MB" else f"{tick:,g}")}</text>')
    for index, (label, values) in enumerate(rows):
        y = 6 + index * row_height
        body.append(f'<text class="ink" x="{plot_left - 10}" y="{y + bar - 2}" text-anchor="end">{e(label)}</text>')
        x, last = plot_left, max(i for i, value in enumerate(values) if value)
        for part, value in enumerate(values):
            if not value:
                continue
            length = value * scale
            gap = 2 if part != last and length > 3 else 0
            body.append(_bar(x, y, max(length - gap, 0.8), bar, classes[part], rounded=part == last,
                             tip=f"{label} · {parts[part]}：{value_text(value)}", series=part))
            x += length
        body.append(f'<text x="{x + 6:.1f}" y="{y + bar - 2}">{e(value_text(sum(values)))}</text>')
    svg = f'<svg class="viz" viewBox="0 0 {width} {height}" role="img" aria-label="{e(title)}">' + "".join(body) + "</svg>"
    return (chart_head(title, unit) if head else "") + legend(parts, other_last=other) + svg


def donut(parts, center=None, caption=None, radius=54, thickness=16, show_legend=True, other=True, value_text=None):
    """A ring of parts [(name, value)]; the last part is neutral "other" when ``other`` and there are several.
    ``value_text`` writes a value for the legend and the tooltips (default: the number with thousands separators)."""
    value_text = value_text or (lambda value: f"{value:,}")
    parts = [(name, value) for name, value in parts if value]
    total = sum(value for _, value in parts)
    if not total:
        return ""
    width = (radius + thickness) * 2 + 4
    c = width / 2
    arcs, angle = [], -math.pi / 2
    for index, (name, value) in enumerate(parts):
        sweep = value / total * 2 * math.pi
        gap = 0.03 if len(parts) > 1 else 0
        start, end = angle + gap / 2, angle + sweep - gap / 2
        is_other = other and index == len(parts) - 1 and len(parts) > 2
        color = "var(--other)" if is_other or index >= SLOTS else f"var(--s{index + 1})"
        if end > start:
            if len(parts) == 1:
                path = f"M{c},{c - radius}A{radius},{radius} 0 1 1 {c - 0.01},{c - radius}"
            else:
                large = 1 if end - start > math.pi else 0
                x1, y1 = c + radius * math.cos(start), c + radius * math.sin(start)
                x2, y2 = c + radius * math.cos(end), c + radius * math.sin(end)
                path = f"M{x1:.2f},{y1:.2f}A{radius},{radius} 0 {large} 1 {x2:.2f},{y2:.2f}"
            arcs.append(f'<path data-s="{index}" d="{path}" fill="none" stroke-width="{thickness}" style="stroke:{color}">'
                        f"<title>{e(name)}：{e(value_text(value))}（{value / total:.0%}）</title></path>")
        angle += sweep
    label = (f'<text x="{c}" y="{c + 1}" text-anchor="middle" font-size="19" font-weight="650" class="ink">{e(center)}</text>'
             f'<text x="{c}" y="{c + 18}" text-anchor="middle" font-size="11">{e(caption or "")}</text>') if center else ""
    svg = (f'<svg class="viz donut" style="width:{width:.0f}px" viewBox="0 0 {width:.0f} {width:.0f}" role="img" aria-label="{e(caption or "")}">'
           f'<circle class="track" cx="{c}" cy="{c}" r="{radius}" fill="none" stroke-width="{thickness}"/>' + "".join(arcs) + label + "</svg>")
    if not show_legend:
        return svg
    values = [f"{value_text(value)}（{value / total:.0%}）" for _, value in parts]
    return f'<div class="donut-wrap">{svg}{legend([name for name, _ in parts], values, other_last=other and len(parts) > 2)}</div>'


def _squarify(values, x, y, w, h):
    """Squarified treemap rectangles for values in descending order."""
    rects, total = [], sum(values)
    if not values or total <= 0:
        return rects
    areas = [value * w * h / total for value in values]
    while areas:
        short = min(w, h)
        row, best = [], float("inf")
        while areas:
            trial = row + [areas[0]]
            s = sum(trial)
            worst = max(max(trial) * short ** 2 / s ** 2, s ** 2 / (short ** 2 * min(trial)))
            if worst > best:
                break
            row, best = trial, worst
            areas.pop(0)
        s = sum(row)
        if w >= h:
            col, yy = s / h, y
            for a in row:
                rects.append((x, yy, col, a / col))
                yy += a / col
            x, w = x + col, w - col
        else:
            line, xx = s / w, x
            for a in row:
                rects.append((xx, y, a / line, line))
                xx += a / line
            y, h = y + line, h - line
    return rects


def _tiles(rows, width, height, drill_ids=None):
    rects = _squarify([value for _, value, _ in rows], 0, 0, width, height)
    body = []
    for index, ((label, value, tip), (x, y, w, h)) in enumerate(zip(rows, rects)):
        drill = f' data-drill="{e(drill_ids[index])}"' if drill_ids and drill_ids[index] else ""
        body.append(f'<g data-s="{index}"{drill}><rect class="{slot(index)}" x="{x + 1:.1f}" y="{y + 1:.1f}" width="{max(w - 2, 0):.1f}" '
                    f'height="{max(h - 2, 0):.1f}" rx="6"><title>{e(tip)}</title></rect>')
        if w > 64 and h > 36:
            body.append(f'<text x="{x + 10:.1f}" y="{y + 22:.1f}" font-size="13" font-weight="600" style="fill:#fff">{e(label)}</text>'
                        f'<text x="{x + 10:.1f}" y="{y + 39:.1f}" font-size="12" style="fill:rgba(255,255,255,.86)">{e(size(value))}</text>')
        body.append("</g>")
    return (f'<svg class="viz treemap" viewBox="0 0 {width} {height}" role="img">' + "".join(body) + "</svg>")


def treemap(title, unit, rows, drill=None, width=520, height=270, note=None):
    """Areas proportional to value. ``rows``: [(label, value, tooltip)]. ``drill``: {label: [(label, value, tooltip)]},
    the breakdown a tile opens with scripts on."""
    rows = sorted([row for row in rows if row[1] > 0], key=lambda row: -row[1])
    if not rows:
        return ""
    ids = [f"drill-{zlib.crc32(f'{title}/{label}'.encode()):08x}" if drill and drill.get(label) else None for label, _, _ in rows]
    top = f'<div class="top-level">{_tiles(rows, width, height, ids)}' + legend(
        [label for label, _, _ in rows][:SLOTS + 1], [size(value) for _, value, _ in rows][:SLOTS + 1]) + "</div>"
    details = ""
    for (label, _, _), anchor in zip(rows, ids):
        if not anchor:
            continue
        parts = sorted([row for row in drill[label] if row[1] > 0], key=lambda row: -row[1])
        details += (f'<div class="drill" id="{anchor}"><div class="drill-head"><button class="chip" type="button" data-drill-back>← 返回</button>'
                    f'<b>{e(label)}</b><span class="faint">按文件类型</span></div>{_tiles(parts, width, height)}'
                    + legend([name for name, _, _ in parts], [size(value) for _, value, _ in parts]) + "</div>")
    note = f'<p class="faint" style="margin:6px 0 0;font-size:12px">{e(note)}</p>' if note else ""
    return f'<figure class="chart">{chart_head(title, unit)}{top}{details}{note}</figure>'


def bar_list(title, unit, rows, value_text=None):
    """Horizontal bars as a list; a row with details opens to show them. ``rows``: [(label, value, details html)]."""
    rows = [row for row in rows if row[1]]
    if not rows:
        return ""
    value_text = value_text or (lambda value: f"{value:,}")
    top = max(value for _, value, _ in rows)
    out = []
    for label, value, details in rows:
        line = (f'<div class="bar"><span class="name">{e(label)}</span><span class="track">'
                f'<span class="fill" data-grow style="width:{value / top * 100:.2f}%"></span></span>'
                f'<span class="val">{e(value_text(value))}</span></div>')
        out.append(f'<details><summary>{line}</summary><div class="detail">{details}</div></details>' if details else line)
    return f'<figure class="chart bars">{chart_head(title, unit)}' + "".join(out) + "</figure>"


def views(title, unit, entries):
    """Alternative views of one chart, [(label, html)]: a switch shows one at a time; without scripts all are shown."""
    entries = [(label, content) for label, content in entries if content]
    if not entries:
        return ""
    body = "".join(f'<div class="view" data-label="{e(label)}"><div class="view-title faint">{e(label)}</div>{content}</div>'
                   for label, content in entries)
    return (f'<figure class="chart views"><div class="chart-head"><b>{e(title)}</b><div class="view-bar"></div></div>{body}</figure>')


# -- pictures (for the screenshot comparison of a later phase) ------------------------------------------------------


def thumbnails(entries, ratio="9/16", min_width=160):
    """A grid of pictures that open large. ``entries``: [dict(src=path below the report folder, caption, note=None,
    full=None)]; ``full`` is a larger copy shown when the picture opens, else the picture itself is shown."""
    body = "".join(f'<figure class="thumb"><a href="{e(row.get("full") or row["src"])}" data-zoom data-caption="{e(row["caption"])}">'
                   f'<img alt="{e(row.get("alt") or row["caption"])}" src="{e(row["src"])}" loading="lazy"></a>'
                   f'<figcaption>{e(row["caption"])}' + (f'<span class="note">{e(row["note"])}</span>' if row.get("note") else "")
                   + "</figcaption></figure>" for row in entries)
    return f'<div class="thumbs" style="--ratio:{e(ratio)};--min:{int(min_width)}px">{body}</div>'


def animations(entries, min_width=170):
    """A grid of looping GIF pictures on their dark ground; a reader who turned motion off gets the still picture.
    ``entries``: [dict(gif=path, still=path, caption, note)]."""
    body = "".join(f'<figure class="thumb motion"><a href="{e(row["gif"])}" data-zoom data-caption="{e(row["caption"])}"><picture>'
                   f'<source media="(prefers-reduced-motion: reduce)" srcset="{e(row["still"])}">'
                   f'<img alt="{e(row["caption"])}" src="{e(row["gif"])}" loading="lazy"></picture></a>'
                   f'<figcaption>{e(row["caption"])}<span class="note">{e(row["note"])}</span></figcaption></figure>' for row in entries)
    return f'<div class="thumbs" style="--ratio:1;--min:{int(min_width)}px">{body}</div>'


def compare(left, right, title=None):
    """Two pictures side by side, for example a recording frame and the matching screen; with scripts they can also
    be laid over each other with a slider, and each opens large. ``left``/``right``: dict(src=path, caption, full=None),
    ``full`` a larger copy shown when the picture opens."""
    head = (f'<div class="chart-head"><b>{e(title or "对照")}</b><button class="chip" type="button" data-slide aria-pressed="false">'
            f'{icon("compare")}<span>滑动对比</span></button></div>')
    pair = "".join(f'<figure><a href="{e(side.get("full") or side["src"])}" data-zoom data-caption="{e(side["caption"])}">'
                   f'<img alt="{e(side["caption"])}" src="{e(side["src"])}" loading="lazy"></a><figcaption>{e(side["caption"])}'
                   "</figcaption></figure>" for side in (left, right))
    slide = (f'<div class="slide"><img alt="" src="{e(right["src"])}"><img class="top" alt="" src="{e(left["src"])}">'
             '<input type="range" min="0" max="100" value="50" aria-label="对比位置"></div>')
    return f'<div class="compare">{head}<div class="pair">{pair}</div>{slide}</div>'


# -- conclusions, figures and style (gameplay, art, competitors) ------------------------------------------------------


def answers(entries):
    """Short answers side by side: [(title, icon name, text)]."""
    entries = [row for row in entries if row[2]]
    return (f'<div class="answers" style="--cols:{len(entries)}">' + "".join(card(f"<p>{e(text)}</p>", title, name) for title, name, text in entries)
            + "</div>") if entries else ""


def points(rows, min_width=250):
    """Named points with a sentence each: [dict(name, detail, amount)]."""
    return f'<div class="points" style="--min:{int(min_width)}px">' + "".join(
        f'<div class="point"><b>{e(row["name"])}' + (f'<span class="amount">{e(row["amount"])}</span>' if row.get("amount") else "")
        + f'</b><span class="d">{e(row["detail"])}</span></div>' for row in rows) + "</div>"


def verdicts(columns):
    """Strengths, weaknesses and what to take over: [(title, icon name, class, [dict(name, detail)])]."""
    return grid(*(card("<ul>" + "".join(f"<li><b>{e(row['name'])}</b><span>{e(row['detail'])}</span></li>" for row in rows) + "</ul>",
                       title, name, cls) for title, name, cls, rows in columns if rows), cols=3, even=True).replace('class="grid', 'class="verdicts grid', 1)


def counted_card(body, title, icon_name=None):
    """A card of counted facts, marked as program statistics."""
    head = (f'<div class="card-title">{icon(icon_name) if icon_name else ""}<span>{e(title)}</span>'
            f'<span class="pill">程序统计</span></div>')
    return f'<div class="card">{head}{body}</div>'


def flow(steps, loop=True):
    """Numbered steps of a loop: [(name, detail)]."""
    body = "".join(f'<div class="step"><b>{e(name)}</b><span>{e(detail)}</span></div>' for name, detail in steps)
    return f'<div class="flow">{body}' + ('<div class="loop">↻ 回到第 1 步</div>' if loop else "") + "</div>"


def swatches(colors, wide=False):
    """Colour chips: [(hex, caption)]."""
    return f'<div class="swatches{" wide" if wide else ""}">' + "".join(
        f'<div class="swatch{" wide" if wide else ""}" title="{e(caption)}"><i style="background:{e(hex)}"></i>{e(caption)}</div>'
        for hex, caption in colors) + "</div>"


def prompt(text, label="出图提示词", negative=None):
    """A prompt to copy; ``negative`` is shown below it."""
    full = text + (f"\n\nNegative: {negative}" if negative else "")
    neg = f'\n<span class="label">反向提示词</span>{e(negative)}' if negative else ""
    return (f'<div class="prompt" data-text="{e(full)}"><span class="label">{e(label)}</span>{e(text)}{neg}'
            '<button class="chip" type="button" data-copy>复制</button></div>')


def facts(rows):
    """Small figure list: [(label, value)]."""
    return '<div class="facts">' + "".join(f"<div><b>{e(value)}</b>{e(label)}</div>" for label, value in rows if value not in (None, "")) + "</div>"


def link(url, text):
    return f'<a class="source" href="{e(url)}" rel="noreferrer noopener" target="_blank">{e(text)}</a>'

