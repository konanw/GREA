package testkit

import (
	"time"

	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
)

func mysqlTestConfig(dir string) *config.Config {
	owners := map[kernel.Owner]config.MySQLOwner{}
	for _, o := range []kernel.Owner{kernel.LoginData, kernel.WorldData, kernel.GameData, kernel.BillingData, kernel.ChatData} {
		owners[o] = config.MySQLOwner{DSNFile: dir + "/dsn", MaxOpen: 16, MaxIdle: 4, ConnMaxLifetime: config.Duration(time.Minute)}
	}
	c := &config.Config{Storage: config.Storage{Driver: "mysql", MySQL: owners},
		Limits: config.Limits{RPCTimeout: config.Duration(5 * time.Second)}}
	c.SetBase(dir)
	return c
}
