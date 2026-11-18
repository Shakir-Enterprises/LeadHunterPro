/** Order Set-Cookie responses so the most recent auth action finishes last. */
export function createAuthMutationQueue() {
  let tail: Promise<unknown> = Promise.resolve();
  return function enqueue<T>(operation: () => Promise<T>): Promise<T> {
    const task = tail.then(operation);
    tail = task.catch(() => undefined);
    return task;
  };
}
