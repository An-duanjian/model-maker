// A candidate never owns the live draft or history. The caller is the only publisher.
export function beginEdit({ version, target, baseline, initial, project, valid, changed }) {
  let open = true,
    preview = initial;
  const current = now => {
    if (now.version !== version || now.target !== target) open = false;
    return open;
  };
  return {
    read: now => (current(now) ? preview : null),
    update(now, input) {
      if (!current(now)) return false;
      const next = project(baseline, input, preview);
      if (!valid(next)) return false;
      preview = next;
      return true;
    },
    finish(now, publish) {
      if (!current(now)) {
        open = false;
        return false;
      }
      open = false;
      if (!changed(baseline, preview)) return false;
      publish(preview);
      return true;
    },
    cancel() {
      open = false;
    },
  };
}
