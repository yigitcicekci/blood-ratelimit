package main

// Optional, fixture-only accepted GCRA path using upstream redis_rate v10.0.1.
import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/go-redis/redis_rate/v10"
	"github.com/redis/go-redis/v9"
)

type report struct {
	Attempts  int     `json:"attempts"`
	Allowed   int     `json:"allowed"`
	ElapsedNS int64   `json:"elapsed_ns"`
	SamplesNS []int64 `json:"samples_ns"`
}

func integer(text string, lower, upper int) (int, error) {
	n, err := strconv.Atoi(text)
	if err != nil || n < lower || n > upper || strconv.Itoa(n) != text {
		return 0, errors.New("fixture integer outside bound")
	}
	return n, nil
}

func run() error {
	args := os.Args[1:]
	if len(args) != 10 {
		return errors.New("invalid fixture invocation")
	}
	address, err := url.Parse(args[0])
	if err != nil {
		return err
	}
	port, err := integer(address.Port(), 1, 65535)
	if err != nil || fmt.Sprintf("redis://127.0.0.1:%d/0", port) != args[0] ||
		args[1] != "bench" || args[3] != "100" || args[4] != "1" {
		return errors.New("only local 100-identity single-budget GCRA fixture supported")
	}
	mode := args[2]
	if mode != "accepted" && mode != "seed" {
		return errors.New("accepted-only fixture")
	}
	offset, err := integer(args[5], 0, 99)
	if err != nil {
		return err
	}
	seconds, err := integer(args[6], 1, 30)
	if err != nil {
		return err
	}
	maxAttempts, err := integer(args[7], 1, 4_900_000)
	if err != nil {
		return err
	}
	sampleEvery, err := integer(args[8], 1, 4_900_000)
	if err != nil || (maxAttempts-1)/sampleEvery+1 > 32768 {
		return errors.New("invalid sample stride")
	}
	pid, err := integer(args[9], 1, 2_147_483_647)
	if err != nil {
		return err
	}
	weight := 1
	if mode == "seed" {
		if offset != 0 || maxAttempts != 100 {
			return errors.New("invalid seed workload")
		}
		weight = 1000
	}
	ctx := context.Background()
	client := redis.NewClient(&redis.Options{
		Addr: fmt.Sprintf("127.0.0.1:%d", port),
		DB:   0, PoolSize: 1, MaxRetries: -1,
		DialTimeout: 2 * time.Second, ReadTimeout: 5 * time.Second,
		WriteTimeout: 5 * time.Second, PoolTimeout: 5 * time.Second,
	})
	defer client.Close()
	info, err := client.Info(ctx, "server").Result()
	if err != nil {
		return err
	}
	matched := false
	for _, line := range strings.Split(info, "\n") {
		if strings.TrimSpace(line) == fmt.Sprintf("process_id:%d", pid) {
			matched = true
		}
	}
	if !matched {
		return errors.New("unexpected datastore process")
	}

	limiter := redis_rate.NewLimiter(client)
	limit := redis_rate.Limit{Rate: 1, Burst: 50_000, Period: time.Second}
	samples := make([]int64, 0)
	attempts := 0
	start := time.Now()
	duration := time.Duration(seconds) * time.Second
	for attempts < maxAttempts && time.Since(start) < duration {
		key := fmt.Sprintf("bench:id-%d", (offset+attempts)%100)
		t0 := time.Now()
		result, err := limiter.AllowN(ctx, key, limit, weight)
		if err != nil {
			return err
		}
		if attempts%sampleEvery == 0 {
			samples = append(samples, time.Since(t0).Nanoseconds())
		}
		if result.Allowed != weight {
			return errors.New("unexpected denial in accepted-path fixture")
		}
		attempts++
	}
	return json.NewEncoder(os.Stdout).Encode(report{attempts, attempts, time.Since(start).Nanoseconds(), samples})
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, "Go reference fixture failed:", err)
		os.Exit(1)
	}
}
