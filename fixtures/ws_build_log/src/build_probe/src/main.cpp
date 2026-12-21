int main()
{
#ifdef ROSLENS_FIXTURE_BAD_SOURCE
  return missing_fixture_return;
#else
  return 0;
#endif
}
