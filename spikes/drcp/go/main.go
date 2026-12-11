// go-ora over DRCP: two requests at once, then 30 one at a time, then idle with the pool open.
package main

import (
	"database/sql"
	"fmt"
	"os"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"

	go_ora "github.com/sijms/go-ora/v2"
)

func main() {
	dsn := regexp.MustCompile(`(?i)\(\s*connect_data\s*=`).ReplaceAllString(os.Getenv("DB_DSN"), "(CONNECT_DATA=(SERVER=POOLED)"+boundary())
	opts := map[string]string{}
	if strings.Contains(strings.ToLower(dsn), "(protocol=tcps)") {
		opts["SSL"] = "true"
	}
	db, err := sql.Open("oracle", go_ora.BuildJDBC(os.Getenv("DRCP_USER"), os.Getenv("DRCP_PASSWORD"), dsn, opts))
	if err != nil {
		fmt.Println("open error:", err)
		return
	}
	db.SetMaxOpenConns(2)
	db.SetMaxIdleConns(2)
	var wg sync.WaitGroup
	for i := 0; i < 2; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if _, err := db.Exec("begin dbms_session.sleep(1); end;"); err != nil {
				fmt.Println("burst error:", strings.SplitN(err.Error(), "\n", 2)[0])
			}
		}()
	}
	wg.Wait()
	var ts []float64
	for i := 0; i < 30; i++ {
		t := time.Now()
		var x int
		if err := db.QueryRow("select 1 from dual").Scan(&x); err != nil {
			fmt.Println("query error:", strings.SplitN(err.Error(), "\n", 2)[0])
			break
		}
		ts = append(ts, float64(time.Since(t).Microseconds())/1000)
	}
	if len(ts) > 0 {
		sort.Float64s(ts)
		fmt.Printf("go-ora 2.9.0: median %.1f ms over %d requests (pool get, query, put back)\n", ts[len(ts)/2], len(ts))
	}
	fmt.Println("IDLE")
	time.Sleep(30 * time.Second)
	t := time.Now()
	var x int
	if err := db.QueryRow("select 1 from dual").Scan(&x); err != nil {
		fmt.Println("after idle: error:", strings.SplitN(err.Error(), "\n", 2)[0])
	} else {
		fmt.Printf("after idle: a request succeeded in %.1f ms\n", float64(time.Since(t).Microseconds())/1000)
	}
	db.Close()
}

func boundary() string {
	if b := os.Getenv("DRCP_BOUNDARY"); b != "" {
		return "(POOL_BOUNDARY=" + b + ")"
	}
	return ""
}
