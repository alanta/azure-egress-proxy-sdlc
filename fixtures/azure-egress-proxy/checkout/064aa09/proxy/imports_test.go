// The packages only the proxy's tests import at 064aa09.
package main

import (
	_ "github.com/sirupsen/logrus/hooks/test"
	_ "github.com/stripe/smokescreen/pkg/smokescreen/acl/v1"
	_ "github.com/stripe/smokescreen/pkg/smokescreen/metrics"
)
