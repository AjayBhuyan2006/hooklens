/**
 * Where a delivery job stands, in the words the screens use.
 *
 * A pending job that has already been tried is a scheduled RETRY. It is kept
 * apart from "failed" (gave up) so nobody mistakes "will try again" for "done".
 */
export function jobState(job) {
  if (job.status === 'pending') return job.current_attempt > 0 ? 'retrying' : 'waiting'
  return job.status
}
