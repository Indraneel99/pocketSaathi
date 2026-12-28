import { AppHome } from "./home";

export default async function AppPage({ searchParams }: PageProps<"/app">) {
  const params = await searchParams;
  return <AppHome welcome={params.welcome === "1"} />;
}
