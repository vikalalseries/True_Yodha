import { useQuery } from "@tanstack/react-query"

import { careerSkillPath } from "@/lib/career-skill-path"
import { dataKeys } from "@/lib/domain-data"
import { useAuth } from "@/lib/hooks/use-auth"

export function useCareerSkillPath() {
  const { token, ready } = useAuth()
  return useQuery({
    queryKey: dataKeys.careerSkillPath(),
    queryFn: () => careerSkillPath.get(token!),
    enabled: !!ready && !!token,
    staleTime: 60 * 1000,
  })
}
