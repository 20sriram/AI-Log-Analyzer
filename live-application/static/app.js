const el = (id) => document.getElementById(id);

function showFeedback(element, message, isError = false) {
  element.textContent = message;
  element.className = `feedback ${isError ? "err" : "ok"}`;
}

function formatCurrency(value) {
  return `$${Number(value || 0).toFixed(2)}`;
}

function createBadge(text, type) {
  const span = document.createElement("span");
  span.className = `badge badge-${type}`;
  span.textContent = text;
  return span;
}

async function fetchDashboard() {
  const res = await fetch("/api/dashboard");
  const data = await res.json();

  const accounts = data.accounts || [];
  const transactions = data.transactions || [];
  const settings = data.settings || {};

  // Update KPIs
  const totalBalance = accounts.reduce((sum, acc) => sum + Number(acc.balance || 0), 0);
  const successCount = transactions.filter((t) => t.status === "SUCCESS").length;
  const successRate = transactions.length
    ? Math.round((successCount / transactions.length) * 100)
    : 100;

  el("kpiBalance").textContent = formatCurrency(totalBalance);
  el("kpiTxCount").textContent = String(transactions.length);
  el("kpiSuccessRate").textContent = `${successRate}%`;

  // Update forwarding toggle & status
  el("forwardToggle").checked = Boolean(settings.forward_to_analyzer);
  el("analyzerStatus").textContent = settings.last_forward_status || "idle";

  // Populate account dropdown (preserve selection if possible)
  const select = el("payAccount");
  const prevValue = select.value;
  select.innerHTML = "";
  accounts.forEach((acc) => {
    const opt = document.createElement("option");
    opt.value = acc.id;
    opt.textContent = `${acc.name} (${formatCurrency(acc.balance)})`;
    select.appendChild(opt);
  });
  if (prevValue && accounts.some((a) => String(a.id) === prevValue)) {
    select.value = prevValue;
  }

  // Render transactions table
  const txBody = el("transactionsBody");
  txBody.innerHTML = "";
  if (transactions.length === 0) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 6;
    cell.textContent = "No transactions yet. Submit a payment above.";
    cell.style.color = "#94a3b8";
    row.appendChild(cell);
    txBody.appendChild(row);
  } else {
    transactions.forEach((tx) => {
      const row = document.createElement("tr");

      const refCell = document.createElement("td");
      refCell.textContent = tx.reference;

      const accCell = document.createElement("td");
      accCell.textContent = tx.account_name;

      const merchantCell = document.createElement("td");
      merchantCell.textContent = tx.merchant;

      const amtCell = document.createElement("td");
      amtCell.textContent = formatCurrency(tx.amount);

      const statusCell = document.createElement("td");
      statusCell.appendChild(
        createBadge(tx.status, tx.status === "SUCCESS" ? "success" : "error")
      );

      const timeCell = document.createElement("td");
      timeCell.textContent = tx.created_at;

      row.append(refCell, accCell, merchantCell, amtCell, statusCell, timeCell);
      txBody.appendChild(row);
    });
  }

  // Render accounts table
  const accBody = el("accountsBody");
  accBody.innerHTML = "";
  accounts.forEach((acc) => {
    const row = document.createElement("tr");
    const values = [
      String(acc.id),
      acc.name,
      acc.email,
      formatCurrency(acc.balance),
      acc.created_at,
    ];
    values.forEach((val) => {
      const td = document.createElement("td");
      td.textContent = val;
      row.appendChild(td);
    });
    accBody.appendChild(row);
  });
}

async function fetchLogs() {
  const service = el("filterService").value;
  const level = el("filterLevel").value;
  const params = new URLSearchParams({ limit: "120" });
  if (service) params.set("service", service);
  if (level) params.set("level", level);

  const res = await fetch(`/api/logs?${params.toString()}`);
  const data = await res.json();
  const logs = data.logs || [];

  el("kpiLogCount").textContent = String(logs.length);
  if (data.settings) {
    el("analyzerStatus").textContent = data.settings.last_forward_status || "idle";
  }

  const stream = el("logStream");
  stream.innerHTML = "";
  if (logs.length === 0) {
    const empty = document.createElement("div");
    empty.style.color = "#94a3b8";
    empty.textContent = "No logs match the current filter.";
    stream.appendChild(empty);
    return;
  }

  logs.forEach((entry) => {
    const row = document.createElement("div");
    row.className = "log-entry";

    const ts = document.createElement("span");
    ts.className = "log-ts";
    ts.textContent = entry.timestamp;

    const svc = document.createElement("span");
    svc.className = "log-svc";
    svc.textContent = entry.service;

    const lvlWrap = document.createElement("span");
    const lvlType =
      entry.level === "ERROR"
        ? "error"
        : entry.level === "WARNING"
        ? "warning"
        : "info";
    lvlWrap.appendChild(createBadge(entry.level, lvlType));

    const msg = document.createElement("span");
    msg.className = "log-msg";
    msg.textContent = entry.message;

    row.append(ts, svc, lvlWrap, msg);
    stream.appendChild(row);
  });
}

el("paymentForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const feedback = el("paymentFeedback");

  const payload = {
    account_id: Number(el("payAccount").value),
    merchant: el("payMerchant").value.trim(),
    amount: el("payAmount").value,
    method: el("payMethod").value,
    simulation: el("paySimulation").value,
  };

  try {
    const res = await fetch("/api/payments", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showFeedback(feedback, `${data.error || "Payment failed"} (${data.reference || ""})`, true);
    } else {
      showFeedback(
        feedback,
        `Payment ${data.reference} succeeded! New balance: ${formatCurrency(data.new_balance)}`
      );
      el("payMerchant").value = "";
      el("payAmount").value = "";
    }
  } catch (err) {
    showFeedback(feedback, "Network error while processing payment", true);
  }

  await fetchDashboard();
  await fetchLogs();
});

el("accountForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const feedback = el("accountFeedback");

  const payload = {
    name: el("accName").value.trim(),
    email: el("accEmail").value.trim(),
    balance: el("accBalance").value,
  };

  try {
    const res = await fetch("/api/accounts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showFeedback(feedback, data.error || "Failed to create account", true);
    } else {
      showFeedback(feedback, `Account created for ${data.name} (ID ${data.id})`);
      el("accName").value = "";
      el("accEmail").value = "";
    }
  } catch (err) {
    showFeedback(feedback, "Network error while creating account", true);
  }

  await fetchDashboard();
  await fetchLogs();
});

el("burstBtn").addEventListener("click", async () => {
  await fetch("/api/simulate-burst", { method: "POST" });
  await fetchLogs();
});

el("clearLogsBtn").addEventListener("click", async () => {
  await fetch("/api/logs/clear", { method: "POST" });
  await fetchLogs();
});

el("refreshLogsBtn").addEventListener("click", fetchLogs);
el("filterService").addEventListener("change", fetchLogs);
el("filterLevel").addEventListener("change", fetchLogs);

el("forwardToggle").addEventListener("change", async (e) => {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ forward_to_analyzer: e.target.checked }),
  });
  await fetchLogs();
});

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const target = btn.dataset.tab;
    el("tab-transactions").classList.toggle("hidden", target !== "transactions");
    el("tab-accounts").classList.toggle("hidden", target !== "accounts");
  });
});

(async function init() {
  await fetchDashboard();
  await fetchLogs();
  setInterval(fetchLogs, 3000);
})();
