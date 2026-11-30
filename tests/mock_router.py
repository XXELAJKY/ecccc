"""Simulácia webu routera (SmartClient-like): prihlásenie, záložky, tabuľky table.listTable s posúvaním po dávkach.

Nie je to kópia skutočného rozhrania: slúži na overenie logiky ovládača (login, záložky, posúvanie, výber cieľa).
"""
from __future__ import annotations

import http.server
import json
import threading

N_HISTORY = 130

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>mock</title>
<style>
 .headerButton{display:inline-block;width:110px;padding:4px;border:1px solid #999}
 .scroller{overflow-anchor:none;height:180px;overflow-y:auto;border:1px solid #333;width:1500px}
 table.listTable{border-collapse:collapse} table.listTable td{padding:3px 8px;border-bottom:1px solid #ddd;height:22px}
 .tab{display:inline-block;padding:6px 12px;cursor:pointer;border:1px solid #888} .hidden{display:none}
</style></head><body>
<div style="display:none"><span>dest-1.example</span><span>dest-2.example</span></div>
<div id="login"><input id="u"><input type="password" id="p"><button onclick="doLogin()">Login</button><div id="err"></div></div>
<div id="app" class="hidden">
  <div><span class="tab" onclick="show('t1')">History of transfers</span><span class="tab" onclick="show('t2')">Forward Cache</span><span class="tab" onclick="show('t3')">Log Files</span></div>
  <div id="t1"></div><div id="t2" class="hidden"></div><div id="t3" class="hidden"></div>
</div>
<script>
const HIST = %(hist)s, FW = %(fw)s, ITEMS = %(items)s, LOG = %(log)s;
function doLogin(){
  if (document.getElementById('u').value==='reader' && document.getElementById('p').value==='secret'){
    document.getElementById('login').classList.add('hidden'); document.getElementById('app').classList.remove('hidden'); init();
  } else document.getElementById('err').textContent='Bad credentials';
}
function show(id){ for (const t of ['t1','t2','t3']) document.getElementById(t).classList.toggle('hidden', t!==id); }
// grid s virtualizaciou: v DOM je vzdy len okno ~12 riadkov podla scrollTop
function grid(host, headers, rows){
  const wrap=document.createElement('div');
  const hb=document.createElement('div'); headers.forEach(h=>{const b=document.createElement('div'); b.className='headerButton'; b.textContent=h; hb.appendChild(b);}); wrap.appendChild(hb);
  const sc=document.createElement('div'); sc.className='scroller'; const body=document.createElement('div'); sc.appendChild(body); wrap.appendChild(sc); host.appendChild(wrap);
  const H=28, WIN=12; const spacerTop=document.createElement('div'), spacerBot=document.createElement('div');
  const t=document.createElement('table'); t.className='listTable'; body.append(spacerTop,t,spacerBot);
  function render(){
    const first=Math.max(0, Math.floor(sc.scrollTop/H)); const last=Math.min(rows.length, first+WIN);
    t.innerHTML=''; for(let i=first;i<last;i++){ const tr=t.insertRow(); rows[i].forEach(c=>{const td=tr.insertCell(); td.textContent=c;}); }
    spacerTop.style.height=(first*H)+'px'; spacerBot.style.height=((rows.length-last)*H)+'px';
  }
  sc.addEventListener('scroll', render); render(); return {wrap, set(r){rows=r; render();}};
}
function init(){
  const t1=document.getElementById('t1');
  // ako na skutocnom routeri: prazdna 'hlavickova' kopia tabulky predchadza tabulke s datami
  grid(t1, HIST.h, []);
  grid(t1, HIST.h, HIST.rows);
  grid(t1, ['Date','Recipient','Patient','UID','Modalities','# of Series'], []);
  grid(t1, ['Date','Recipient','Patient','UID','Modalities','# of Series'], [['2026-05-01 11:00','site-2.example','PACIENT-S Test','1.2.900','MR','3']]);
  const t2=document.getElementById('t2');
  grid(t2, FW.h, []);
  const fw=grid(t2, FW.h, FW.rows);
  grid(t2, ['Order','Patient','UID','To send','Send attempts'], []);
  const items=grid(t2, ['Order','Patient','UID','To send','Send attempts'], []);
  // klik na riadok cieľa vyberie cieľ a zobrazí jeho zásielky
  fw.wrap.addEventListener('click', e=>{ const d=e.target.closest('td'); if(!d) return; const dest=d.parentElement.cells[1].textContent; items.set(ITEMS[dest]||[]); });
  const pre=document.createElement('pre'); pre.textContent=LOG; document.getElementById('t3').appendChild(pre);
}
</script></body></html>"""


def build_page() -> str:
    hist = {"h": ["Date", "Sender", "Patient", "Patient ident.", "UID", "Modalities", "Description", "# of Series", "# of Images", "Size", "Completed", "Start time", "End time"],
            "rows": [[f"2026-05-01 {10 + i // 60:02d}:{i % 60:02d}", f"site-{i % 3 + 1}.example", f"PACIENT-{i:03d} Test", f"{i:06d}", f"1.2.3.{i}", "MR",
                      "Hlava", "2", str(100 + i), "50.5 MiB", "Yes", f"2026-05-01 {10 + i // 60:02d}:{i % 60:02d}:00", f"2026-05-01 {10 + i // 60:02d}:{i % 60:02d}:30"]
                     for i in range(N_HISTORY)]}
    fw = {"h": ["Order", "Destination", "Destination Name", "Size", "# of Studies", "Created"],
          "rows": [["1", "dest-1.example", "Ambulancia A", "177.99 MiB", "1", "2026-05-01 12:00:00"], ["2", "dest-2.example", "Ambulancia B", "10 MiB", "1", "2026-05-01 12:05:00"]]}
    items = {"dest-1.example": [["1", "PACIENT-X Test", "1.2.3", "461", "1187"]], "dest-2.example": [["1", "PACIENT-Y Test", "1.2.4", "12", "3"]]}
    log = ("2026-05-01 10:00:01,100 ERROR [t] x.DcmCStoreForwardPlugin: Error creating association to [dest-1.example@10.0.0.20:2380] from [router-a]\n"
           "A-ASSOCIATE-RJ[result: 1 - rejected-permanent, source: 1 - service-user, reason: 7 - called-AE-title-not-recognized]]\n")
    return PAGE % {"hist": json.dumps(hist), "fw": json.dumps(fw), "items": json.dumps(items), "log": json.dumps(log)}


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = build_page().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def start() -> tuple[http.server.ThreadingHTTPServer, str]:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/index.html"
