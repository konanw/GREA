"""Candidate project-layout identifiers shared by recovery and development.

Recovery writes ``projectLayout`` into candidate manifests
(``grea.recovery.layout.standard``); development decides how to adopt a
candidate from it.  The recovery module's bytes key checkpoint reuse, so it
keeps its own spelling and a test asserts the two agree.
"""

VERSION = 'grea-project-layout/2.3.0'
PREVIOUS_VERSIONS = ('grea-project-layout/2.2.0', 'grea-project-layout/2.1.0')
