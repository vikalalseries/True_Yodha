import { queryOptions } from "@tanstack/react-query"
import { jobs } from "@/lib/api"
import { dataKeys } from "@/lib/domain-data"

/** One job as a list shows it, by id: the opening someone picked on a job page,
 *  or a link to a job that is on none of their lists (#82). */
export function jobCardQuery(token: string, jobId: string) {
  return queryOptions({
    queryKey: dataKeys.jobCard(jobId),
    queryFn: () => jobs.card(token, jobId),
    staleTime: 10 * 60 * 1000,
    retry: false,
  })
}
