(function () {
  "use strict";

  // Dashboard-Tab "Pläne" für das plan_follow-Plugin (read-only).
  // Backend: /api/plugins/agentiker-plan-follow (dashboard/plugin_api.py).
  // Kein dist/-Ordner: plugin-deploy schliesst "dist" aus, daher app.js.

  var SDK = window.__HERMES_PLUGIN_SDK__;
  if (!SDK) return;

  var React = SDK.React;
  var h = React.createElement;
  var useState = SDK.hooks.useState;
  var useEffect = SDK.hooks.useEffect;
  var useCallback = SDK.hooks.useCallback;

  var C = SDK.components;
  var Card = C.Card, CardHeader = C.CardHeader, CardTitle = C.CardTitle, CardContent = C.CardContent;
  var Badge = C.Badge, Button = C.Button, Input = C.Input;
  var Select = C.Select, SelectOption = C.SelectOption;

  var BASE = "/api/plugins/agentiker-plan-follow";
  var SCOPES = [
    { value: "open", label: "Offen" },
    { value: "finished", label: "Umgesetzt" },
    { value: "archived", label: "Archiviert" },
    { value: "all", label: "Alle (aktiv)" }
  ];
  var SORTS = [
    { value: "updated", label: "Zuletzt aktiv" },
    { value: "created", label: "Erstellt" },
    { value: "progress", label: "Fortschritt" },
    { value: "plan_id", label: "Plan-ID" },
    { value: "goal", label: "Ziel" }
  ];

  function errText(e) {
    if (!e) return "";
    return String(e.message ? e.message : e);
  }

  function fmtTime(iso) {
    if (!iso) return "";
    if (SDK.utils && SDK.utils.isoTimeAgo) {
      try { return SDK.utils.isoTimeAgo(iso); } catch (e) { /* fallback */ }
    }
    return String(iso).slice(0, 16).replace("T", " ");
  }

  function pct(progress) {
    if (!progress || typeof progress.percent !== "number") return 0;
    return Math.max(0, Math.min(100, progress.percent));
  }

  function statusBadge(status, planStatus) {
    if (status === "open") {
      return h(Badge, { tone: "secondary" }, "offen");
    }
    if (status === "finished") {
      return h(Badge, { tone: "success" }, planStatus === "aborted" ? "abgebrochen" : "umgesetzt");
    }
    return h(Badge, { tone: "outline" }, "archiviert");
  }

  function taskTone(status) {
    if (status === "completed") return "success";
    if (status === "in_progress") return "warning";
    if (status === "blocked" || status === "aborted") return "destructive";
    if (status === "pending") return "secondary";
    return "outline";
  }

  function ProgressBar(props) {
    var value = props.value || 0;
    return h("div", { className: "w-full" },
      h("div", { className: "h-1.5 w-full rounded bg-muted overflow-hidden" },
        h("div", { className: "h-full bg-primary", style: { width: value + "%" } })
      ),
      props.label ? h("div", { className: "text-xs text-muted-foreground mt-1" }, props.label) : null
    );
  }

  function Kpi(props) {
    return h("div", { className: "rounded-md border p-3 flex flex-col gap-1" },
      h("div", { className: "text-xs text-muted-foreground" }, props.label),
      h("div", { className: "text-xl font-semibold" }, String(props.value == null ? "–" : props.value)),
      props.hint ? h("div", { className: "text-xs text-muted-foreground" }, props.hint) : null
    );
  }

  function SectionCard(props) {
    return h(Card, null,
      h(CardHeader, null,
        h(CardTitle, { className: "text-base flex items-center gap-2 flex-wrap" },
          props.title,
          props.count != null ? h(Badge, { tone: "outline" }, String(props.count)) : null
        )
      ),
      h(CardContent, null,
        props.empty
          ? h("div", { className: "text-xs text-muted-foreground" }, props.emptyText || "keine")
          : props.children
      )
    );
  }

  function PlanRow(props) {
    var plan = props.plan;
    var prog = plan.progress || { total: plan.task_count || 0, completed: 0, percent: 0 };
    var sessions = plan.active_sessions || [];
    var dueText = ((prog.completed || 0) + (prog.aborted || 0)) + "/" + (prog.total || 0) + " Tasks";
    return h("div", {
      className: "rounded-md border p-3 cursor-pointer hover:bg-muted/40 transition-colors",
      role: "button",
      tabIndex: 0,
      onClick: props.onOpen,
      onKeyDown: function (e) { if (e.key === "Enter" || e.key === " ") { props.onOpen(); } }
    },
      h("div", { className: "flex items-start justify-between gap-3 flex-wrap" },
        h("div", { className: "min-w-0 flex-1" },
          h("div", { className: "flex items-center gap-2 flex-wrap" },
            h("span", { className: "text-sm font-medium" }, plan.goal || plan.plan_id),
            statusBadge(plan.status, plan.plan_status)
          ),
          h("div", { className: "text-xs text-muted-foreground mt-1 break-all" }, plan.plan_id),
          plan.current_task_name
            ? h("div", { className: "text-xs mt-1" },
                "Aktuell: " + plan.current_task + " — " + plan.current_task_name)
            : null
        ),
        h("div", { className: "flex flex-col items-end gap-1" },
          h("div", { className: "flex items-center gap-1 flex-wrap justify-end" },
            plan.overdue_count ? h(Badge, { tone: "destructive" }, plan.overdue_count + " fällig") : null,
            plan.review_open ? h(Badge, { tone: "warning" }, plan.review_open + " Review offen") : null,
            plan.stage_stale ? h(Badge, { tone: "warning" }, "Stage stale " + plan.stage_stale) : null,
            sessions.length ? h(Badge, { tone: "success" }, "Session läuft") : null,
            plan.next_due ? h(Badge, { tone: "outline" }, "fällig " + plan.next_due) : null
          ),
          h("div", { className: "text-xs text-muted-foreground" },
            (plan.updated ? fmtTime(plan.updated) : plan.created ? fmtTime(plan.created) : ""))
        )
      ),
      h("div", { className: "mt-2" },
        h(ProgressBar, {
          value: pct(prog),
          label: dueText + " · " + pct(prog) + "%" + (plan.completed_at ? " · erledigt " + fmtTime(plan.completed_at) : "")
        })
      )
    );
  }

  function TaskItem(props) {
    var t = props.task;
    var stage = t.stage;
    var gates = stage && stage.gates ? Object.keys(stage.gates).map(function (k) {
      return k + "=" + (stage.gates[k] || "?");
    }).join(" ") : "";
    return h("div", { className: "border-t py-2" },
      h("div", { className: "flex items-center gap-2 flex-wrap" },
        h("span", { className: "text-xs text-muted-foreground" }, t.id),
        h(Badge, { tone: taskTone(t.status) }, t.status || "?"),
        h("span", { className: "text-sm" }, t.name || ""),
        t.overdue ? h(Badge, { tone: "destructive" }, "überfällig") : null,
        t.due ? h(Badge, { tone: "outline" }, "fällig " + t.due) : null,
        t.review_profile && t.review_profile !== "none"
          ? h(Badge, { tone: t.review_state === "changes" ? "warning" : "secondary" },
              "Review " + t.review_profile + (t.review_state ? " (" + t.review_state + ")" : ""))
          : null,
        stage
          ? h(Badge, { tone: stage.stale ? "warning" : "outline" },
              "Stage " + (stage.stage || "?") + " · " + (stage.gate || stage.status || "?") +
              (stage.grade ? " · " + stage.grade : ""))
          : null,
        t.kind ? h(Badge, { tone: "outline" }, t.kind) : null
      ),
      h("div", { className: "text-xs text-muted-foreground mt-1 flex flex-wrap gap-x-4 gap-y-1" },
        t.files && t.files.length
          ? h("span", null, "Files: " + t.files.join(", "))
          : null,
        t.depends_on && t.depends_on.length
          ? h("span", null, "Depends: " + t.depends_on.join(", "))
          : null,
        t.verify ? h("span", { className: "break-all" }, "Verify: " + t.verify) : null,
        t.acceptance && t.acceptance.length
          ? h("span", null, "Akzeptanz: " + t.acceptance.join(" | "))
          : null,
        gates ? h("span", null, "Gates: " + gates) : null,
        t.completed_at ? h("span", null, "erledigt " + fmtTime(t.completed_at)) : null
      )
    );
  }

  function PlanDetail(props) {
    var st = useState(null);
    var plan = st[0], setPlan = st[1];
    var er = useState(null);
    var error = er[0], setError = er[1];

    useEffect(function () {
      var alive = true;
      // R19-B1: Detail immer ohne scope-Filter holen — Overview-Panels zeigen aktive
      // Plaene auch bei Listenfilter "Archiviert"; ?scope=archived lieferte 404.
      SDK.fetchJSON(BASE + "/plans/" + encodeURIComponent(props.planId))
        .then(function (data) { if (alive) { setPlan(data); setError(null); } })
        .catch(function (e) { if (alive) { setError(errText(e)); } });
      return function () { alive = false; };
    }, [props.planId, props.scope, props.tick]);

    if (error) {
      return h(Card, null,
        h(CardHeader, null,
          h(CardTitle, { className: "flex items-center gap-2 flex-wrap" },
            h(Button, { size: "sm", ghost: true, onClick: props.onBack }, "← Zurück"),
            "Plan",
            h(Badge, { tone: "destructive" }, "Fehler")
          )
        ),
        h(CardContent, null,
          h("div", { className: "text-sm text-destructive" }, error),
          h(Button, { size: "sm", outlined: true, onClick: props.onReload }, "Neu laden")
        )
      );
    }
    if (!plan) {
      return h(Card, null,
        h(CardHeader, null, h(CardTitle, null, "Plan wird geladen…")),
        h(CardContent, null, h("div", { className: "text-xs text-muted-foreground" }, props.planId))
      );
    }

    var tasks = plan.tasks || [];
    var prog = plan.progress || { total: tasks.length, completed: 0, percent: 0 };
    var sessions = plan.sessions || [];
    var groupKeys = plan.parallel_groups && typeof plan.parallel_groups === "object"
      ? Object.keys(plan.parallel_groups) : [];
    var taskById = {};
    tasks.forEach(function (t) { taskById[t.id] = t; });

    return h("div", { className: "flex flex-col gap-4" },
      h(Card, null,
        h(CardHeader, null,
          h(CardTitle, { className: "flex items-center gap-2 flex-wrap" },
            h(Button, { size: "sm", ghost: true, onClick: props.onBack }, "← Zurück"),
            plan.goal || plan.plan_id,
            statusBadge(plan.status, plan.plan_status),
            plan.overdue_count ? h(Badge, { tone: "destructive" }, plan.overdue_count + " überfällig") : null,
            plan.stage_stale ? h(Badge, { tone: "warning" }, "Stage stale " + plan.stage_stale) : null,
            sessions.length ? h(Badge, { tone: "success" }, "Session läuft") : null
          )
        ),
        h(CardContent, null,
          h("div", { className: "text-xs text-muted-foreground break-all mb-2" }, plan.plan_id),
          h("div", { className: "grid grid-cols-2 md:grid-cols-4 gap-x-6 gap-y-1 text-xs" },
            h("span", { className: "text-muted-foreground" }, "Erstellt"),
            h("span", null, plan.created ? fmtTime(plan.created) : "–"),
            h("span", { className: "text-muted-foreground" }, "Zuletzt geändert"),
            h("span", null, plan.updated ? fmtTime(plan.updated) : "–"),
            h("span", { className: "text-muted-foreground" }, "Abgeschlossen"),
            h("span", null, plan.completed_at ? fmtTime(plan.completed_at) : "–"),
            h("span", { className: "text-muted-foreground" }, "Repo"),
            h("span", { className: "break-all" }, plan.repo || "–")
          ),
          h("div", { className: "mt-3" },
            h(ProgressBar, {
              value: pct(prog),
              label: ((prog.completed || 0) + (prog.aborted || 0)) + "/" + (prog.total || 0) + " Tasks · " + pct(prog) + "%"
            })
          ),
          sessions.length
            ? h("div", { className: "text-xs text-muted-foreground mt-2" },
                "Sessions: " + sessions.map(function (s) {
                  return s.session_id.slice(0, 14) + "… (" + (s.cwd || "?") + ")";
                }).join(", "))
            : null
        )
      ),

      h(SectionCard, { title: "Tasks", count: tasks.length },
        tasks.map(function (t) { return h(TaskItem, { key: t.id, task: t }); })
      ),

      groupKeys.length
        ? h(SectionCard, { title: "Parallel-Gruppen", count: groupKeys.length },
            groupKeys.map(function (gk) {
              var g = plan.parallel_groups[gk] || {};
              var ids = Array.isArray(g.tasks) ? g.tasks : [];
              return h("div", { key: gk, className: "border-t py-2 text-xs" },
                h("span", { className: "font-medium" }, gk),
                " (" + (g.status || "?") + "): ",
                ids.map(function (id) {
                  var t = taskById[id];
                  return id + " [" + (t ? t.status : "?") + "]";
                }).join(", ")
              );
            })
          )
        : null,

      (plan.roadmap || plan.roadmap_id || plan.phase)
        ? h(SectionCard, { title: "Roadmap" },
            h("div", { className: "text-xs" },
              plan.roadmap_id ? h("div", null, "Roadmap-ID: " + plan.roadmap_id) : null,
              plan.phase ? h("div", null, "Phase: " + plan.phase) : null,
              plan.roadmap ? h("pre", { className: "text-xs overflow-auto mt-1" },
                JSON.stringify(plan.roadmap, null, 2)) : null
            )
          )
        : null
    );
  }

  function App() {
    var ovSt = useState(null);
    var overview = ovSt[0], setOverview = ovSt[1];
    var ovErrSt = useState(null);
    var ovErr = ovErrSt[0], setOvErr = ovErrSt[1];

    var scSt = useState("open");
    var scope = scSt[0], setScope = scSt[1];
    var qSt = useState("");
    var q = qSt[0], setQ = qSt[1];
    var soSt = useState("updated");
    var sort = soSt[0], setSort = soSt[1];

    var liSt = useState([]);
    var list = liSt[0], setList = liSt[1];
    var ltSt = useState(0);
    var listTotal = ltSt[0], setListTotal = ltSt[1];
    var leSt = useState(null);
    var listErr = leSt[0], setListErr = leSt[1];

    var selSt = useState(function () {
      try {
        var params = new URLSearchParams(window.location.search || "");
        return params.get("plan") || "";
      } catch (e) { return ""; }
    });
    var selected = selSt[0], setSelected = selSt[1];
    var tickSt = useState(0);
    var tick = tickSt[0], setTick = tickSt[1];

    var loadOverview = useCallback(function () {
      SDK.fetchJSON(BASE + "/overview?limit=100")
        .then(function (data) { setOverview(data); setOvErr(null); })
        .catch(function (e) { setOvErr(errText(e)); });
    }, []);

    useEffect(function () {
      loadOverview();
      var timer = setInterval(function () {
        if (typeof document === "undefined" || document.visibilityState !== "hidden") {
          loadOverview();
        }
      }, 30000);
      return function () { clearInterval(timer); };
    }, [loadOverview, tick]);

    useEffect(function () {
      var alive = true;
      var timer = setTimeout(function () {
        var url = BASE + "/plans?scope=" + encodeURIComponent(scope) +
          "&q=" + encodeURIComponent(q) + "&sort=" + encodeURIComponent(sort) + "&limit=200";
        SDK.fetchJSON(url)
          .then(function (data) {
            if (!alive) return;
            setList(data.plans || []);
            setListTotal(data.total || 0);
            setListErr(null);
          })
          .catch(function (e) { if (alive) { setListErr(errText(e)); } });
      }, 200);
      return function () { alive = false; clearTimeout(timer); };
    }, [scope, q, sort, tick]);

    var openPlan = useCallback(function (planId) {
      setSelected(planId);
      try {
        var url = window.location.pathname + "?plan=" + encodeURIComponent(planId);
        window.history.replaceState(null, "", url);
      } catch (e) { /* egal */ }
    }, []);
    var closePlan = useCallback(function () {
      setSelected("");
      try {
        window.history.replaceState(null, "", window.location.pathname);
      } catch (e) { /* egal */ }
    }, []);

    var stats = (overview && overview.stats) || {};
    var overdue = (overview && overview.overdue) || [];
    var dueSoon = (overview && overview.due_soon) || [];
    var stageHot = (overview && overview.stage_hot) || [];
    var sessions = (overview && overview.sessions) || [];
    var locks = (overview && overview.locks) || [];
    var roadmaps = (overview && overview.roadmaps) || [];

    var dueRows = [];
    overdue.forEach(function (item) {
      dueRows.push({ item: item, overdue: true });
    });
    dueSoon.forEach(function (item) {
      dueRows.push({ item: item, overdue: false });
    });

    return h("div", { className: "flex flex-col gap-4" },
      h(Card, null,
        h(CardHeader, null,
          h(CardTitle, { className: "flex items-center gap-2 flex-wrap" },
            "Pläne",
            h(Badge, { tone: "outline" }, "plan_follow"),
            overview && overview.generated_at
              ? h(Badge, { tone: "secondary" }, "Stand " + fmtTime(overview.generated_at))
              : null
          )
        ),
        h(CardContent, null,
          ovErr ? h("div", { className: "text-sm text-destructive" },
            "Fehler beim Laden: " + ovErr) : null,
          h("div", { className: "grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3" },
            h(Kpi, { label: "Offene Pläne", value: stats.open_plans,
              hint: (stats.active_plans || 0) + " mit current_task" }),
            h(Kpi, { label: "Umgesetzt", value: stats.finished_plans, hint: "alle Tasks zu" }),
            h(Kpi, { label: "Archiviert", value: stats.archived_plans }),
            h(Kpi, { label: "Tasks erledigt", value: stats.completed_tasks,
              hint: (stats.completion_rate || 0) + "% Quote" }),
            h(Kpi, { label: "Überfällig", value: stats.overdue_tasks }),
            h(Kpi, { label: "Stage stale", value: stats.stage_stale_tasks })
          ),
          h("div", { className: "mt-3 flex items-center gap-2" },
            h(Button, {
              size: "sm",
              outlined: true,
              onClick: function () { setTick(function (n) { return n + 1; }); }
            }, "Aktualisieren")
          )
        )
      ),

      selected
        ? h(PlanDetail, {
            planId: selected,
            scope: scope,
            tick: tick,
            onBack: closePlan,
            onReload: function () { setTick(function (n) { return n + 1; }); }
          })
        : h("div", { className: "flex flex-col gap-4" },
            h(Card, null,
              h(CardHeader, null,
                h(CardTitle, { className: "text-base flex items-center gap-2 flex-wrap" },
                  "Pläne",
                  h(Badge, { tone: "outline" }, String(listTotal))
                )
              ),
              h(CardContent, null,
                h("div", { className: "flex flex-wrap gap-2 items-center mb-3" },
                  SCOPES.map(function (sc) {
                    return h(Button, {
                      key: sc.value,
                      size: "sm",
                      outlined: scope !== sc.value,
                      ghost: scope === sc.value,
                      onClick: function () { setScope(sc.value); }
                    }, sc.label);
                  }),
                  h("div", { style: { flex: "1 1 180px", minWidth: "160px" } },
                    h(Input, {
                      value: q,
                      placeholder: "Suche: Ziel, Plan-ID, Task, Repo",
                      onChange: function (e) { setQ(e.target.value); }
                    })
                  ),
                  h("div", { style: { width: "170px" } },
                    h(Select, {
                      value: sort,
                      onValueChange: function (v) { setSort(v); }
                    }, SORTS.map(function (so) {
                      return h(SelectOption, { key: so.value, value: so.value }, so.label);
                    }))
                  )
                ),
                listErr ? h("div", { className: "text-sm text-destructive" }, "Fehler: " + listErr) : null,
                !listErr && list.length === 0
                  ? h("div", { className: "text-xs text-muted-foreground" }, "Keine Pläne in diesem Filter.")
                  : h("div", { className: "flex flex-col gap-2" },
                      list.map(function (plan) {
                        return h(PlanRow, {
                          key: plan.plan_id,
                          plan: plan,
                          onOpen: function () { openPlan(plan.plan_id); }
                        });
                      })
                    )
              )
            ),

            h("div", { className: "grid grid-cols-1 lg:grid-cols-2 gap-4" },
              h(SectionCard, {
                title: "Fällig / Überfällig",
                count: dueRows.length,
                empty: dueRows.length === 0,
                emptyText: "keine fälligen Tasks"
              },
                dueRows.map(function (row, idx) {
                  var item = row.item;
                  return h("div", {
                    key: item.plan_id + "/" + item.task_id + "/" + idx,
                    className: "border-t py-1 text-xs cursor-pointer hover:underline",
                    onClick: function () { openPlan(item.plan_id); }
                  },
                    h(Badge, { tone: row.overdue ? "destructive" : "warning" }, item.due),
                    " ",
                    h("span", { className: "font-medium" }, item.plan_id),
                    " · " + item.task_id + " " + (item.task_name || ""),
                    h("span", { className: "text-muted-foreground" },
                      row.overdue ? " (" + (-item.days_left) + " Tage überfällig)" : " (in " + item.days_left + " Tagen)")
                  );
                })
              ),

              h(SectionCard, {
                title: "Läuft gerade",
                count: sessions.length + locks.length,
                empty: sessions.length === 0 && locks.length === 0,
                emptyText: "keine aktiven Sessions/Locks"
              },
                sessions.map(function (s, idx) {
                  return h("div", {
                    key: "s" + idx,
                    className: "border-t py-1 text-xs cursor-pointer hover:underline",
                    onClick: function () { if (s.plan_id) openPlan(s.plan_id); }
                  },
                    h(Badge, { tone: "success" }, "Session"),
                    " ",
                    h("span", { className: "font-medium" }, s.plan_id || "?"),
                    " · " + (s.session_id || "").slice(0, 12) + "…",
                    s.last_seen ? " · " + fmtTime(s.last_seen) : ""
                  );
                }),
                locks.map(function (lk, idx) {
                  return h("div", { key: "l" + idx, className: "border-t py-1 text-xs" },
                    h(Badge, { tone: "outline" }, "Lock"),
                    " ",
                    h("span", { className: "break-all" }, lk.path),
                    lk.heartbeat ? " · " + fmtTime(lk.heartbeat) : ""
                  );
                })
              ),

              h(SectionCard, {
                title: "Stage-Brennpunkte",
                count: stageHot.length,
                empty: stageHot.length === 0,
                emptyText: "keine aktiven Stage-States"
              },
                stageHot.map(function (s, idx) {
                  var info = s.stage_info || {};
                  return h("div", {
                    key: "h" + idx,
                    className: "border-t py-1 text-xs cursor-pointer hover:underline",
                    onClick: function () { openPlan(s.plan_id); }
                  },
                    h(Badge, { tone: info.stale ? "warning" : "secondary" },
                      (info.stage || "?") + " · " + (info.gate || info.status || "?")),
                    " ",
                    h("span", { className: "font-medium" }, s.plan_id),
                    " · " + s.task_id + " " + (s.task_name || ""),
                    info.stale ? " (stale)" : ""
                  );
                })
              ),

              h(SectionCard, {
                title: "Roadmaps",
                count: roadmaps.length,
                empty: roadmaps.length === 0,
                emptyText: "keine Roadmaps"
              },
                roadmaps.map(function (rm) {
                  return h("div", { key: rm.id, className: "border-t py-2" },
                    h("div", { className: "flex items-center gap-2 flex-wrap text-xs" },
                      h("span", { className: "font-medium" }, rm.name),
                      h(Badge, { tone: rm.percent >= 100 ? "success" : "outline" }, rm.percent + "%"),
                      h("span", { className: "text-muted-foreground" },
                        (rm.phases_done || 0) + "/" + (rm.phases_total || 0) + " Phasen")
                    ),
                    rm.goal ? h("div", { className: "text-xs text-muted-foreground mt-1" }, rm.goal) : null,
                    (rm.phases || []).length
                      ? h("div", { className: "text-xs text-muted-foreground mt-1" },
                          rm.phases.map(function (ph) {
                            return (ph.id || ph.name) + "[" + (ph.status || "?") + "]";
                          }).join(" · "))
                      : null
                  );
                })
              )
            )
          )
    );
  }

  window.__HERMES_PLUGINS__.register("agentiker-plan-follow", App);
})();
