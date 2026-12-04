# Schedule company crawls by eligibility in one application process

Career sites vary in response time and can impose cooldowns, so Job Scout will dispatch the oldest eligible company crawl into a bounded pool instead of assigning fixed time slots. A company has at most one active crawl and one pending scheduled occurrence, and manual starts count toward the same start-to-start cadence and respect upstream limits. The first release coordinates web and Telegram work in one application process per database. Standalone CLI crawls run separately from the app.
