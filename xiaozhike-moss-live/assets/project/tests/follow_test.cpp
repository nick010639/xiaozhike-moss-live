#include "../firmware/main/follow_core.h"
#include <cassert>
#include <cstdlib>
#include <cstdio>

int main() {
    follow::Head head;
    uint32_t now = 0;
    auto step = [&](bool left, bool right) {
        const int pan = head.horizontal(), tilt = head.vertical();
        const bool moved = head.tick(now, left, right, now * 1337);
        now += 20;
        assert(std::abs(head.horizontal() - pan) <= 2);
        assert(std::abs(head.vertical() - tilt) <= 2);
        assert(head.horizontal() >= 30 && head.horizontal() <= 150);
        assert(head.vertical() >= 60 && head.vertical() <= 99);
        return moved;
    };
    for (int i=0; i<220; ++i) assert(!step(true,false)); // boot obstruction
    for (int i=0; i<10; ++i) assert(!step(false,false));
    assert(!step(true,false));
    for (int i=0; i<10; ++i) assert(!step(false,false)); // bounce
    for (int i=0; i<50; ++i) step(true,false);
    assert(head.horizontal() == 150 && head.vertical() >= 98);
    for (int i=0; i<100; ++i) step(false,true);
    assert(head.horizontal() == 30);
    for (int i=0; i<20; ++i) step(true,true);
    assert(head.horizontal() == 30);
    for (int i=0; i<45; ++i) step(false,false);
    for (int i=0; i<10; ++i) step(true,false);
    assert(head.horizontal() > 30); // immediately reacquire during search
    for (int i=0; i<400; ++i) step(false,false);
    assert(head.horizontal()==90 && head.vertical()==90);
    for (int i=0; i<1000; ++i) assert(!step(false,false));
    now = UINT32_MAX - 1000;
    for (int i=0; i<100000; ++i) step(i%73<18, i%57<24);
    assert(follow::duty(90)==1228);
    std::puts("PASS: quiet start, debounce, pan, tilt, limits, reacquisition, return, timer wrap");
}
