// 轻量交互：确认提交、异步加购、订单状态轮询
(function () {
  document.addEventListener("submit", function (e) {
    const form = e.target;
    const msg = form.dataset.confirm;
    if (msg && !window.confirm(msg)) {
      e.preventDefault();
    }
  });

  // 订单状态轮询：详情页每 15 秒刷新一次状态提示
  const poller = document.querySelector("[data-poll-order]");
  if (poller) {
    const orderNo = poller.getAttribute("data-poll-order");
    const badge = document.getElementById("live-status");
    setInterval(async function () {
      try {
        const res = await fetch("/api/order/" + orderNo + "/status");
        if (!res.ok) return;
        const data = await res.json();
        if (badge && data.status_text) {
          badge.textContent = data.status_text;
          badge.dataset.status = data.status;
        }
        if (["signed", "cancelled", "refunded"].indexOf(data.status) >= 0) {
          location.reload();
        }
      } catch (err) {
        /* 忽略网络抖动 */
      }
    }, 15000);
  }

  // 加购（店铺页无刷新）
  document.querySelectorAll("[data-add-cart]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      const dishId = btn.getAttribute("data-add-cart");
      const body = new FormData();
      body.append("dish_id", dishId);
      body.append("qty", 1);
      const res = await fetch("/student/cart/add", { method: "POST", body: body, headers: { "X-Requested-With": "fetch" } });
      const data = await res.json();
      if (data.code === 0) {
        document.getElementById("cart-count").textContent = data.count;
        document.getElementById("cart-bar").style.display = "flex";
      } else {
        alert(data.message);
      }
    });
  });
})();
