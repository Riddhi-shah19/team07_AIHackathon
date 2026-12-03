/* Customer Portal interaction script */

const $ = (id) => document.getElementById(id);

document.addEventListener("DOMContentLoaded", () => {
  $("customer-case-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errBox = $("cust-error");
    errBox.classList.add("hidden");

    const btn = $("btn-submit-case");
    btn.disabled = true;
    btn.textContent = "Submitting...";

    try {
      const payload = {
        customer_name: $("cust-name").value.trim(),
        customer_email: $("cust-email").value.trim(),
        category: $("cust-category").value,
        severity: $("cust-severity").value,
        product_version: $("cust-version").value,
        subject: $("cust-subject").value.trim(),
        description: $("cust-description").value.trim(),
      };
      const res = await fetch("/api/customer/cases", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Unable to submit case.");
      }

      $("conf-case-id").textContent = data.case_id;
      $("conf-subject").textContent = data.subject;
      $("confirmation-card").classList.remove("hidden");
      $("customer-case-form").reset();
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.textContent = "Submit Support Case";
    }
  });

  $("btn-new-case").addEventListener("click", () => {
    $("confirmation-card").classList.add("hidden");
  });
});
