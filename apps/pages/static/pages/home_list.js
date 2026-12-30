// The list on the signed-out home page: ticks an item without leaving the page. Each row is a real form, so
// without this script it posts and comes back. The server's answer is the list; nothing is counted here.
function homeList() {
  return {
    problem: "",

    async toggle(form) {
      const button = form.querySelector("button");
      if (button.disabled) return;
      const wasListed = button.getAttribute("aria-pressed") === "true";
      this.problem = "";
      button.disabled = true;
      button.setAttribute("aria-pressed", String(!wasListed));
      try {
        const response = await fetch(form.getAttribute("action"), {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "fetch" },
        });
        // Signed in since the page was opened: the home page is not theirs any more.
        if (response.redirected) return window.location.reload();
        if (response.status === 409) throw new Error((await response.json()).message);
        if (!response.ok) throw new Error();
        this.show(await response.json());
        form.setAttribute("action", wasListed ? form.dataset.add : form.dataset.remove);
      } catch (error) {
        button.setAttribute("aria-pressed", String(wasListed));
        this.problem = error.message || "That didn't save. Try again in a few minutes.";
      } finally {
        button.disabled = false;
      }
    },

    show({ count, names, more }) {
      this.$refs.count.textContent = count;
      this.$refs.names.replaceChildren(
        ...names.map((name) => {
          const row = document.createElement("li");
          row.className = "py-2 break-words";
          row.textContent = name;
          return row;
        }),
      );
      this.$refs.more.textContent = `and ${more} more`;
      this.$refs.more.hidden = !more;
      this.$refs.empty.hidden = count > 0;
      this.$refs.see.hidden = count === 0;

      const link = document.querySelector("[data-your-list]");
      if (link) {
        link.hidden = count === 0;
        link.setAttribute("aria-label", `Your list, ${count} item${count === 1 ? "" : "s"}`);
        link.querySelector(".sbl-badge").textContent = count;
      }
      document.querySelector("[data-header-signup]")?.classList.toggle("max-sm:hidden", count > 0);
    },
  };
}
