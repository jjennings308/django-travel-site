// A checklist tick on the trip page (trip-page critique 2026-12-22, F12). The box flips at once and
// the tick posts in the background; if it doesn't save, the box goes back, says why, and offers Retry.
// The post carries the wanted state ("done"), not a toggle, so a retry can't undo itself.
function checklistTick(ticked) {
  return {
    on: ticked,
    busy: false,
    problem: "",
    async save(form) {
      if (this.busy) return;
      var want = !this.on;
      var data = new FormData(form);
      data.set("done", want ? "1" : "0");
      this.problem = "";
      this.busy = true;
      this.on = want;
      try {
        var response = await fetch(form.action, {
          method: "POST",
          body: data,
          headers: { "X-Requested-With": "fetch" },
        });
        // 204 is the only success. A signed-out session is redirected to the sign-in page and fetch
        // follows it to a 200, which is not a saved tick.
        if (response.status !== 204) throw response;
      } catch (failure) {
        this.on = !want;
        this.problem = this.reason(failure);
      }
      this.busy = false;
    },
    reason(failure) {
      if (failure instanceof Response) {
        if (failure.status === 403 || failure.status === 404) return "Not saved: you can't change this list.";
        if (failure.status === 200) return "Not saved: sign in again, then retry.";
        return "Not saved: something went wrong.";
      }
      return navigator.onLine === false ? "Not saved: you're offline." : "Not saved: no connection.";
    },
  };
}
