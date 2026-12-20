"""Local styles for the standalone report. No fonts or assets are fetched."""
STYLE = """
:root{color-scheme:light;--ink:#142728;--muted:#526664;--line:#ccd9d5;--green:#16654d}
*{box-sizing:border-box}body{margin:0;color:var(--ink);background:#f1f5f3;font:16px/1.5 Inter,"Segoe UI",sans-serif}
main{max-width:1060px;margin:auto;padding:44px 24px 70px}h1,h2,p,dl,dd,figure{margin:0}
h1{font-size:clamp(30px,5vw,48px);letter-spacing:-.045em;line-height:1.1;margin-bottom:25px}
h2{font-size:25px;letter-spacing:-.035em}dt,.duration,.timeline time,figcaption{font-size:13px;color:var(--muted)}
.totals,.measurements{display:flex;flex-wrap:wrap;gap:16px 32px}.totals{padding:19px 24px;background:#183c38;color:white;border-radius:12px}
.totals div{min-width:80px;flex:1}.totals dt{color:#c6dcd5}.totals dd{font-size:29px;font-weight:650;font-variant-numeric:tabular-nums}
.run{margin-top:24px;padding:24px;border:1px solid var(--line);border-radius:12px;background:white}
header,.case>summary{display:flex;align-items:center;gap:12px}header{justify-content:space-between}
.badge{display:inline-block;border-radius:5px;padding:3px 9px;font-size:12px;font-weight:700;white-space:nowrap;color:#354955;background:#e7edf0}
.passed{color:#145840;background:#dcf2e6}.error,.failed{color:#872c23;background:#ffe4db}.blocked,.incomplete{color:#70460d;background:#fff0c9}
.facts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 24px;margin:18px 0;padding-bottom:18px;border-bottom:1px solid var(--line)}
.facts dd{font-size:14px;overflow-wrap:anywhere}.case{border-bottom:1px solid var(--line)}.case:last-child{border-bottom:0}
summary{cursor:pointer}summary:focus-visible{outline:3px solid #368e76;outline-offset:2px}.case>summary{padding:14px 0}
.case>summary:before{content:"▸";color:var(--muted)}.case[open]>summary:before{content:"▾"}.name{font-weight:600;flex:1;overflow-wrap:anywhere}
.duration{font-variant-numeric:tabular-nums}.casebody{padding:0 0 18px 22px}.casebody>p,.missing{color:var(--muted);font-size:14px}
.measurements{padding:12px 16px;background:#eff7f3;border-radius:8px;margin:6px 0 14px}.measurements dd{font-size:24px;color:var(--green);font-weight:650}
.gallery{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:12px;margin:10px 0}
figure{min-width:0;border:1px solid var(--line);border-radius:8px;padding:10px;background:#fafcfb}figcaption{margin-bottom:8px}
img{display:block;max-width:100%;height:auto}.timeline{font-size:14px;margin-top:12px}.timeline ol{margin:10px 0 0;padding:0;list-style:none}
.timeline li{display:flex;gap:12px;border-left:2px solid var(--line);padding:3px 12px;overflow-wrap:anywhere}.timeline time{min-width:82px;font-variant-numeric:tabular-nums}
.diagnostic{white-space:pre-wrap;overflow-wrap:anywhere}.run>p{margin:12px 0}
@media(max-width:600px){main{padding:24px 12px}.run{padding:16px}.facts{grid-template-columns:1fr}.totals{gap:10px}.totals div{min-width:64px}.casebody{padding-left:0}.duration{font-size:11px}}
@media print{main{max-width:none;padding:0}.run{break-inside:auto}.case,figure{break-inside:avoid}}
"""

STYLE += """
nav{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:16px}nav a{color:var(--green);font-size:14px}
.units{padding-top:14px}.units>summary{font-weight:600}.zoom{border:0;padding:0;background:transparent;cursor:zoom-in;max-width:100%}
dialog{padding:14px;border:1px solid var(--line);border-radius:10px;max-width:94vw}dialog::backdrop{background:#0a211ecc}
dialog .image-tools{display:flex;align-items:center;gap:8px;justify-content:flex-end;margin-bottom:8px}
dialog .image-tools span{margin-right:auto;overflow-wrap:anywhere}dialog button{padding:4px 12px}
dialog .image-scroll{overflow:auto;max-width:88vw;max-height:78vh}dialog img{max-width:88vw;max-height:78vh;object-fit:contain}
dialog .original img{max-width:none;max-height:none}
"""
IMAGE_VIEWER = """
<dialog aria-label="Screenshot viewer"><form class="image-tools" method="dialog">
<span class="image-caption"></span><button type="button" class="native-size" aria-pressed="false">Actual size</button>
<button>Close</button></form><div class="image-scroll"><img alt=""></div></dialog>
<script>
const viewer=document.querySelector("dialog"), large=viewer.querySelector("img");
const scrollArea=viewer.querySelector(".image-scroll"), sizeButton=viewer.querySelector(".native-size");
function originalSize(enabled) {
  scrollArea.classList.toggle("original", enabled);
  sizeButton.setAttribute("aria-pressed", String(enabled));
  sizeButton.textContent=enabled ? "Fit to screen" : "Actual size";
}
sizeButton.addEventListener("click", () => originalSize(!scrollArea.classList.contains("original")));
document.addEventListener("click", event => {
  const button=event.target.closest(".zoom");
  if(button){ const image=button.querySelector("img"); large.src=image.src; large.alt=image.alt; viewer.querySelector(".image-caption").textContent=image.alt; originalSize(false); viewer.showModal(); }
});
</script>
"""

STYLE += ".environment{margin:0 0 14px;font-size:14px}.environment>summary{color:var(--green);font-weight:600}"
